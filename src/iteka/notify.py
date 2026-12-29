"""Telegram alerts: how the night went, and a warning when there was no night.

Two senders, because a machine that is off cannot say so:
1. The VM sends a summary after every nightly run (`night`), and every 15
   minutes writes "Last finished run: ... Alive: <time>" into the bot's public
   "short description", as a heartbeat (iteka/health.py).
2. GitHub Actions (.github/workflows/heartbeat.yml) reads that heartbeat every
   30 minutes (`check`). It warns when the VM has been silent for 45 minutes
   (power or internet at the VM: someone has to look), and when the last run
   that should be done is not (today's after 15:00 Kazakhstan time,
   yesterday's before). It runs outside the VM, and cannot reach the VM: the
   bot is the meeting point. What it already warned about it keeps in the
   bot's long description, so a silent VM is reported every 6 hours, not
   every 30 minutes.

An alert problem never fails the crawl: `night` logs the error and exits 0.

The bot token is a password. It lives in telegram.env (gitignored, like s3.env)
and in GitHub secrets. It is part of every Telegram URL, so URLs must not be
logged: httpx's own request log is switched off and errors name only the type.

Run:  uv run python -m iteka.notify setup    (once: asks for the token)
      uv run python -m iteka.notify test
"""

import argparse
import getpass
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

log = logging.getLogger("iteka.notify")

ENV_FILE = Path("telegram.env")
KZ_TZ = timezone(timedelta(hours=5))
HEARTBEAT = re.compile(r"Last finished run: (\d{4}-\d\d-\d\d)")
ALIVE = re.compile(r"Alive: (\d{4}-\d\d-\d\d \d\d:\d\d)")
SILENT_AFTER = timedelta(minutes=45)  # the VM beats every 15
REMIND_EVERY = timedelta(hours=6)
WATCH_STATE = re.compile(r"watcher: (\{.*\})")
RESULT = {0: "✅ finished", 1: "⚠️ finished with problems", 2: "⛔ stopped: the site blocked us",
          3: "⏳ the site isn't answering (not a block), trying again every hour"}


class TelegramError(Exception):
    """Safe to log: never contains the token."""


class TelegramUnreachable(TelegramError):
    """No answer at all: no internet here, or Telegram is down."""


def call(token: str, method: str, transport: httpx.BaseTransport | None = None, **params):
    """One Bot API call. Returns the `result` field."""
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs full URLs
    try:
        with httpx.Client(timeout=60, transport=transport) as client:
            reply = client.post(f"https://api.telegram.org/bot{token}/{method}", json=params)
        data = reply.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
        # `from None`: the original error text can contain the URL.
        raise TelegramUnreachable(f"{method}: {type(e).__name__}") from None
    if not data.get("ok"):
        raise TelegramError(f"{method}: {data.get('description', 'unknown error')}")
    return data["result"]


def credentials() -> tuple[str, str] | None:
    load_dotenv(ENV_FILE)
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    return (token, chat) if token and chat else None


def night_text(data_dir: Path, dt: str, code: int | None, attempt: int) -> str:
    """The message after a run. code=None: not finished, will be retried."""
    head = RESULT.get(code, "⚠️ finished with problems") if code is not None else (
        "🔁 not finished, trying again in about an hour")
    lines = [f"iteka {dt}: {head}"]
    for day in sorted((data_dir / "raw" / f"dt={dt}").glob("city=*")):
        city = day.name.removeprefix("city=")
        record = day / "crawl.json"
        if not record.exists():
            lines.append(f"• {city}: not complete")
            continue
        r = json.loads(record.read_text(encoding="utf-8"))
        span = datetime.fromisoformat(r["finished_at"]) - datetime.fromisoformat(r["started_at"])
        failed = f", {r['failed']} failed" if r["failed"] else ""
        lines.append(f"• {city}: {r['pages']} pages{failed}, {span.total_seconds() / 60:.0f} min")
        if r.get("cards", 0) < 0.98 * r.get("listed", 0):
            lines.append(f"  ⚠️ saved {r['cards']} of {r['listed']} products: pages missing?")
    if len(lines) == 1:
        lines.append("No pages saved.")
    if attempt > 1:
        lines.append(f"Took {attempt} attempts (crash, reboot or failed upload).")
    yesterday = (date.fromisoformat(dt) - timedelta(days=1)).isoformat()
    if not (data_dir / "state" / f"nightly-{yesterday}.done").exists():
        lines.append(f"The run of {yesterday} never finished.")
    return "\n".join(lines)


def heartbeat_text(data_dir: Path, now: datetime, crawling: bool = False) -> str:
    """The bot's short description: the newest finished run, "alive", and
    whether a crawl is running right now (then a late run is not an alarm)."""
    done = sorted((data_dir / "state").glob("nightly-*.done"))
    last = ""
    if done:
        dt = done[-1].name.removeprefix("nightly-").removesuffix(".done")
        last = f"Last finished run: {dt} (exit code {done[-1].read_text().strip()}). "
    return f"{last}Alive: {now:%Y-%m-%d %H:%M}" + (", crawling" if crawling else "")


# By this hour (Kazakhstan) the night's run should be finished: it starts at
# 03:00 and usually ends before noon, even after a retry or two.
READY_HOUR = 15


def check_text(description: str, now: datetime) -> str | None:
    """The warning to send, or None if the run that should be done is done.

    `now` is Kazakhstan time. Before READY_HOUR the run that should be done is
    yesterday's: GitHub often starts the scheduled check hours late, after
    midnight in Kazakhstan, when tonight's run has not even started (seen from
    2026-12-21 to 2026-12-25: a false alarm every night).
    """
    due = now.date() if now.hour >= READY_HOUR else now.date() - timedelta(days=1)
    found = HEARTBEAT.search(description)
    if not found or date.fromisoformat(found[1]) >= due:
        return None
    return (f"🔴 iteka: the run of {due} has not finished. Last finished: {found[1]}.\n"
            "The VM may be off, or the run is very late.")


def watch(description: str, state: dict, now: datetime) -> tuple[str | None, dict]:
    """What the outside watcher should send, and its new state.

    `state` remembers what was already sent: {"silent": <alive time>,
    "silent_sent": <iso>, "late": <due date>}.
    """
    state = dict(state)
    alive = ALIVE.search(description)
    if alive:
        seen = datetime.fromisoformat(alive[1]).replace(tzinfo=KZ_TZ)
        if now - seen >= SILENT_AFTER:
            sent = state.get("silent_sent")
            if state.get("silent") == alive[1] and sent and (
                    now - datetime.fromisoformat(sent) < REMIND_EVERY):
                return None, state
            state.update(silent=alive[1], silent_sent=now.isoformat(timespec="minutes"))
            hours = (now - seen).total_seconds() / 3600
            return (f"🔌 iteka VM silent since {seen:%d %b %H:%M} ({hours:.0f} h): "
                    "no heartbeat.\nMost likely power or internet where the VM is.\n"
                    "Needs: 🧑‍🔧 someone at the VM: is it on? is the internet up?\n"
                    "When it is back it will say what happened."), state
        state.pop("silent", None)
        state.pop("silent_sent", None)
    # Late but still crawling: the VM's own stuck check covers a hang.
    late = None if "crawling" in description else check_text(description, now)
    if late:
        due = re.search(r"run of (\S+)", late)[1]
        if state.get("late") == due:
            return None, state
        state["late"] = due
        return late + "\nNeeds: 💻 remote: look at `journalctl -u iteka-nightly`.", state
    return None, state


def find_token(typed: str) -> str | None:
    """The bot token inside what was pasted: terminals can add control codes."""
    found = re.search(r"\d{6,}:[A-Za-z0-9_-]{30,}", typed)
    return found[0] if found else None


def setup() -> None:
    """Ask for the token, find the chat, save both, send a test message."""
    print("Paste with a RIGHT CLICK (Ctrl+V may not work here), then press Enter.")
    while True:
        typed = getpass.getpass("Bot token from @BotFather (stays hidden): ")
        token = find_token(typed)
        if token:
            break
        print(f"Got {len(typed)} characters, but no bot token (123456789:AAH...). Try again.")
    bot = call(token, "getMe")["username"]
    print(f"Now open https://t.me/{bot} and press Start. Waiting up to 3 minutes...")
    chat, offset, deadline = None, 0, time.monotonic() + 180
    while chat is None and time.monotonic() < deadline:
        for update in call(token, "getUpdates", timeout=20, offset=offset):
            offset = update["update_id"] + 1
            who = update.get("message", {}).get("chat", {})
            # Anyone can write to a bot, so ask before sending them reports.
            if who.get("type") == "private" and input(
                f"Send alerts to {who.get('first_name', '?')} (@{who.get('username', '-')})? [y/n] "
            ).strip().lower() == "y":
                chat = str(who["id"])
                break
    if chat is None:
        raise SystemExit("No message arrived. Run setup again.")
    ENV_FILE.touch(mode=0o600)
    ENV_FILE.chmod(0o600)  # readable only by you
    ENV_FILE.write_text(f"TELEGRAM_BOT_TOKEN={token}\nTELEGRAM_CHAT_ID={chat}\n", encoding="utf-8")
    call(token, "sendMessage", chat_id=chat, text="iteka alerts are set up 👋")
    print(f"Saved to {ENV_FILE}. Test message sent. Your chat id is {chat}.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup", help="connect a bot (once)")
    sub.add_parser("test", help="send a test message")
    sub.add_parser("send", help="send one line of text").add_argument("text")
    sub.add_parser("check", help="warn if today's run has not finished")
    night = sub.add_parser("night", help="report one nightly run")
    night.add_argument("--dt", required=True)
    night.add_argument("--code", type=int, help="exit code; leave out if unfinished")
    night.add_argument("--attempt", type=int, default=1)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        if args.cmd == "setup":
            return setup()
        creds = credentials()
        if creds is None:
            log.warning("Telegram is not set up, no message sent")
            return
        token, chat = creds
        if args.cmd == "test":
            call(token, "sendMessage", chat_id=chat, text="iteka: test message")
        elif args.cmd == "send":
            call(token, "sendMessage", chat_id=chat, text=args.text)
        elif args.cmd == "check":
            description = call(token, "getMyShortDescription")["short_description"]
            log.info("heartbeat: %s", description or "none yet")
            saved = WATCH_STATE.search(call(token, "getMyDescription")["description"])
            state = json.loads(saved[1]) if saved else {}
            text, new_state = watch(description, state, datetime.now(KZ_TZ))
            if text:
                call(token, "sendMessage", chat_id=chat, text=text)
            if new_state != state:  # after sending: a lost message is sent again
                call(token, "setMyDescription", description=(
                    "Alerts for the iteka-prices scraper. "
                    f"watcher: {json.dumps(new_state)}"))
        elif args.cmd == "night":
            data_dir = Path(os.environ.get("ITEKA_DATA_DIR", "data"))
            if args.code is not None:  # first: the more important of the two
                call(token, "setMyShortDescription",
                     short_description=heartbeat_text(data_dir, datetime.now(KZ_TZ)))
            call(token, "sendMessage", chat_id=chat,
                 text=night_text(data_dir, args.dt, args.code, args.attempt))
    except TelegramError as e:
        log.error("Telegram: %s", e)
        if args.cmd not in ("night", "send"):  # a lost message must not fail the crawl
            raise SystemExit(1)


if __name__ == "__main__":
    main()
