"""VM health: a heartbeat, self-checks, and a report after every restart.

Telegram messages say what broke and who can fix it, so you know before
going anywhere whether someone has to stand next to the VM:
    🧑‍🔧 someone at the VM   (power, cables, Tailscale login)
    💻 remote                (fixable over SSH)
    🤖 nothing               (it fixes itself)

`check` runs every 15 minutes (iteka-health.timer):
- writes "Alive: <time>" into the bot's short description. GitHub Actions
  reads it every 30 minutes (notify.py `check`) and warns when it goes stale:
  the VM cannot report that it is off, someone outside has to notice;
- checks Tailscale, S3, disk space and a crawler that hangs, and sends one
  message when a problem starts and one when it is gone;
- if Telegram was unreachable for a while (no internet at the VM), says so
  once it is back.

`boot` runs once after every start (iteka-boot.service). It reads how the
previous boot ended in the journal: a clean shutdown writes "Shutting down"
from systemd; a power cut or a frozen host leaves the log simply stopping
(seen on 2026-12-13, 12-15 and 12-26). It also lists the days that were lost.

Messages that cannot be sent wait in data/state/health.json and go out with
the next `check`.

Run:  uv run python -m iteka.health check
      uv run python -m iteka.health boot
"""

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv

from iteka.cities import crawl_day
from iteka.notify import (
    KZ_TZ,
    TelegramError,
    TelegramUnreachable,
    call,
    credentials,
    heartbeat_text,
)

log = logging.getLogger("iteka.health")

DISK_FULL = 90  # percent
STUCK_AFTER = timedelta(hours=2)  # the crawler logs every page, ~every 4 s
OFFLINE_WORTH_TELLING = timedelta(minutes=30)
CRAWLERS = ["iteka-nightly", "iteka-drugs"]

SOMEONE, REMOTE, NOTHING = "🧑‍🔧 someone at the VM", "💻 remote (SSH)", "🤖 nothing, it fixes itself"


@dataclass(frozen=True)
class Problem:
    what: str
    fix: str
    who: str


def problem_text(p: Problem) -> str:
    return f"🟠 iteka VM: {p.what}\nFix: {p.fix}\nNeeds: {p.who}"


# --- checks ------------------------------------------------------------------

def run(*cmd: str) -> str:
    """stdout of a command, "" if it is missing or fails to start."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def tailscale_ok() -> bool:
    try:
        return json.loads(run("tailscale", "status", "--json")).get("BackendState") == "Running"
    except ValueError:
        return False


def s3_ok() -> bool:
    load_dotenv("s3.env")
    endpoint = os.environ.get("S3_ENDPOINT")
    if not endpoint:
        return True  # nothing to check on a machine without S3
    try:
        httpx.get(endpoint, timeout=10)  # any HTTP answer, even 403, means it is up
        return True
    except httpx.HTTPError:
        return False


def disk_percent(path: str = "/") -> int:
    u = shutil.disk_usage(path)
    return round(100 * u.used / u.total)


def crawler_silent_for(now: datetime) -> timedelta | None:
    """How long a running crawler has logged nothing; None if none is running.

    Both units count together: a nightly run waiting for the lock while the
    drug run works is not stuck.
    """
    states = run("systemctl", "is-active", *CRAWLERS).split()
    if not any(s in ("active", "activating") for s in states):
        return None
    args = [a for unit in CRAWLERS for a in ("-u", unit)]
    last = run("journalctl", *args, "-n", "1", "-o", "json", "--no-pager").strip()
    try:
        micros = int(json.loads(last.splitlines()[-1])["__REALTIME_TIMESTAMP"])
    except (ValueError, IndexError, KeyError):
        return None
    return now - datetime.fromtimestamp(micros / 1e6, KZ_TZ)


def current_problems(now: datetime, silent: timedelta | None) -> dict[str, Problem]:
    found = {}
    if not tailscale_ok():
        found["tailscale"] = Problem(
            "Tailscale is down: no uploads to S3, no SSH from your laptop.",
            "at the VM: `sudo tailscale up` (it may ask to log in again)", SOMEONE)
    elif not s3_ok():
        found["s3"] = Problem(
            "S3 (SeaweedFS) isn't answering: uploads fail, pages wait on the VM's disk.",
            "`sudo systemctl restart seaweedfs seaweedfs-s3`", REMOTE)
    pct = disk_percent()
    if pct >= DISK_FULL:
        found["disk"] = Problem(
            f"the disk is {pct}% full.",
            "not urgent: `uv run python -m iteka.storage prune --keep-days 3`, or a bigger disk",
            REMOTE)
    if silent is not None and silent >= STUCK_AFTER:
        found["stuck"] = Problem(
            f"a crawler is running but has logged nothing for {silent.total_seconds() / 3600:.0f} h.",
            "`sudo systemctl restart iteka-nightly iteka-drugs`: it resumes from disk", REMOTE)
    return found


def confirm(known: dict[str, str], suspects: list[str], found: dict[str, Problem]
            ) -> tuple[dict[str, Problem], list[str]]:
    """Problems seen in two checks in a row, and the ones seen only now.

    One sighting is not enough: right after a boot Tailscale needs ~12 s to
    connect, and the first check ran in that gap (2026-12-30: a "Tailscale is
    down" alarm, then "fixed" 3 minutes later). A real problem is reported one
    check (15 min) later; one that is already known stays known.
    """
    confirmed = {k: p for k, p in found.items() if k in known or k in suspects}
    return confirmed, [k for k in found if k not in confirmed]


def changes(before: dict[str, str], now_found: dict[str, Problem]) -> list[str]:
    """Messages for problems that started or ended. `before`: key -> what."""
    texts = [problem_text(p) for k, p in now_found.items() if k not in before]
    texts += [f"✅ iteka VM: fixed: {what}" for k, what in before.items() if k not in now_found]
    return texts


# --- after a restart -----------------------------------------------------------

STOP_CLEAN = re.compile(r"systemd\[1\]: (Shutting down|Reached target (shutdown|final)\.target)")
STOP_REBOOT = re.compile(r"systemd\[1\]: .*(reboot\.target|System Reboot)")


def how_it_stopped(last_lines: list[str]) -> str:
    """'power', 'reboot' or 'shutdown', from the last journal lines of a boot."""
    tail = "\n".join(last_lines)
    if not STOP_CLEAN.search(tail):
        return "power"
    return "reboot" if STOP_REBOOT.search(tail) else "shutdown"


STOP_TEXT = {
    "power": "a power cut, or the machine under the VM was switched off or froze "
             "(no clean shutdown)",
    "reboot": "a planned reboot (a system update, or someone ran reboot)",
    "shutdown": "a clean shutdown: someone turned it off",
}


def lost_days(data_dir: Path, went_down: datetime, came_back: datetime) -> list[date]:
    """Crawl days during the outage that never finished, today excluded."""
    day, today, lost = crawl_day(went_down), crawl_day(came_back), []
    while day < today:
        if not (data_dir / "state" / f"nightly-{day}.done").exists():
            lost.append(day)
        day += timedelta(days=1)
    return lost


def span(d: timedelta) -> str:
    h = int(d.total_seconds() // 3600)
    return f"{h // 24} d {h % 24} h" if h >= 24 else f"{h} h {int(d.total_seconds() // 60) % 60} min"


def boot_text(how: str, went_down: datetime, came_back: datetime, lost: list[date]) -> str:
    lines = [f"🔄 iteka VM is back after {span(came_back - went_down)}",
             f"Down {went_down:%d %b %H:%M} → {came_back:%d %b %H:%M} (Kazakhstan time, ±15 min).",
             f"Cause: {STOP_TEXT[how]}."]
    if lost:
        lines.append("Lost days (prices can't be fetched later): "
                     + ", ".join(f"{d:%d %b}" for d in lost) + ".")
    lines.append("Today's run starts or resumes now; overdue cities catch up after the drug pages.")
    return "\n".join(lines)


def journal_time(line: str) -> datetime:
    return datetime.fromisoformat(line.split(" ", 1)[0]).astimezone(KZ_TZ)


# --- state and sending ----------------------------------------------------------

def load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def flush(state: dict, token: str, chat: str) -> None:
    """Send waiting messages, oldest first; keep the rest if Telegram fails."""
    while state.get("outbox"):
        call(token, "sendMessage", chat_id=chat, text=state["outbox"][0])
        state["outbox"].pop(0)


def check(data_dir: Path) -> None:
    path = data_dir / "state" / "health.json"
    state = load_state(path)
    now = datetime.now(KZ_TZ)
    silent = crawler_silent_for(now)  # None: no crawler running
    found, state["suspects"] = confirm(state.get("problems", {}), state.get("suspects", []),
                                       current_problems(now, silent))
    state.setdefault("outbox", []).extend(changes(state.get("problems", {}), found))
    state["problems"] = {k: p.what for k, p in found.items()}
    creds = credentials()
    try:
        if creds:
            token, chat = creds
            call(token, "setMyShortDescription", short_description=heartbeat_text(
                data_dir, now, crawling=silent is not None))
            if since := state.pop("offline_since", None):
                gone = now - datetime.fromisoformat(since)
                if gone >= OFFLINE_WORTH_TELLING:
                    state["outbox"].append(
                        f"📡 iteka VM: it stayed on, but had no internet (or no Telegram) "
                        f"for {span(gone)}, since {datetime.fromisoformat(since):%d %b %H:%M}. "
                        f"Needs: {NOTHING}, unless it keeps happening (then the router).")
            flush(state, token, chat)
    except TelegramUnreachable as e:
        state.setdefault("offline_since", now.isoformat(timespec="minutes"))
        log.warning("Telegram unreachable (%s), %d message(s) waiting", e, len(state["outbox"]))
    except TelegramError as e:
        log.error("Telegram: %s", e)
    save_state(path, state)
    log.info("problems: %s; seen once: %s", ", ".join(state["problems"]) or "none",
             ", ".join(state["suspects"]) or "none")


def boot(data_dir: Path) -> None:
    path = data_dir / "state" / "health.json"
    state = load_state(path)
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if state.get("boot_id") == boot_id:
        return  # already reported this boot
    state["boot_id"] = boot_id
    previous = run("journalctl", "-b", "-1", "-n", "40", "-o", "short-iso",
                   "--no-pager").strip().splitlines()
    if previous:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        came_back = datetime.now(KZ_TZ) - timedelta(seconds=uptime)
        went_down = journal_time(previous[-1])
        how = how_it_stopped(previous)
        state.setdefault("outbox", []).append(
            boot_text(how, went_down, came_back, lost_days(data_dir, went_down, came_back)))
        state.pop("offline_since", None)  # that silence was the outage itself
    save_state(path, state)
    check(data_dir)  # sends it now if the network is up, else the next check does


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["check", "boot"])
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    data_dir = Path(os.environ.get("ITEKA_DATA_DIR", "data"))
    (boot if args.cmd == "boot" else check)(data_dir)


if __name__ == "__main__":
    main()
