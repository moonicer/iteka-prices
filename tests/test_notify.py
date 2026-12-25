import json
import logging
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from iteka.notify import TelegramError, call, check_text, find_token, night_text

TOKEN = "123:SECRET"


def finished_city(data_dir, city, failed=0, cards=100):
    d = data_dir / "raw" / "dt=2026-12-15" / f"city={city}"
    d.mkdir(parents=True)
    (d / "crawl.json").write_text(json.dumps({
        "started_at": "2026-12-14T22:00:00+00:00", "finished_at": "2026-12-15T01:00:00+00:00",
        "pages": 696, "failed": failed, "categories": 180,
        "cards": cards, "listed": 100}))


def test_summary_of_a_clean_night(tmp_path):
    finished_city(tmp_path, "astana")
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "nightly-2026-12-14.done").write_text("0")
    assert night_text(tmp_path, "2026-12-15", 0, 1) == (
        "iteka 2026-12-15: ✅ finished\n• astana: 696 pages, 180 min")


def test_summary_shows_everything_that_went_wrong(tmp_path):
    finished_city(tmp_path, "astana", failed=2)
    (tmp_path / "raw" / "dt=2026-12-15" / "city=taraz").mkdir()
    text = night_text(tmp_path, "2026-12-15", None, 3)
    assert "not finished" in text and "2 failed" in text
    assert "taraz: not complete" in text and "3 attempts" in text
    assert "run of 2026-12-14 never finished" in text


def kz(day: int, hour: int) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=timezone(timedelta(hours=5)))


def test_check_warns_only_when_the_due_run_is_missing():
    beat = "Last finished run: 2026-12-14 (exit code 0)"
    assert check_text(beat, kz(14, 18)) is None
    assert "Last finished: 2026-12-14" in check_text(beat, kz(15, 18))
    assert check_text("", kz(15, 18)) is None  # no run reported yet


def test_a_late_check_after_midnight_is_not_a_false_alarm():
    # GitHub started the 18:00 check at 00:05 the next day: tonight's run has
    # not started yet, and yesterday's finished. No alarm.
    beat = "Last finished run: 2026-12-25 (exit code 0)"
    assert check_text(beat, kz(26, 0)) is None
    # But a VM that missed yesterday is still caught after midnight.
    assert "run of 2026-12-25" in check_text("Last finished run: 2026-12-24", kz(26, 0))


def test_token_never_leaks(caplog):
    def broken(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    with caplog.at_level(logging.DEBUG), pytest.raises(TelegramError) as e:
        call(TOKEN, "getMe", transport=httpx.MockTransport(broken))
    call(TOKEN, "getMe", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"ok": True, "result": {}})))
    assert "SECRET" not in str(e.value) + caplog.text
    assert e.value.__suppress_context__


def test_token_is_found_despite_terminal_control_codes():
    token = "123456789:" + "A" * 35
    assert find_token(f"\x1b[200~{token}\x1b[201~\n") == token
    assert find_token("\x16") is None  # Ctrl+V that was not a paste


def test_summary_warns_when_the_site_lists_more_products(tmp_path):
    finished_city(tmp_path, "astana", cards=80)
    assert "saved 80 of 100 products" in night_text(tmp_path, "2026-12-15", 0, 1)


def test_site_down_is_not_called_a_block(tmp_path):
    (tmp_path / "raw" / "dt=2026-12-15" / "city=astana").mkdir(parents=True)
    text = night_text(tmp_path, "2026-12-15", 3, 1)
    assert "not a block" in text and "blocked" not in text
    assert "astana: not complete" in text
