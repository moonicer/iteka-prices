from datetime import date, datetime, timedelta

from iteka.health import (
    Problem,
    boot_text,
    changes,
    confirm,
    how_it_stopped,
    journal_time,
    lost_days,
)
from iteka.notify import KZ_TZ, heartbeat_text, watch

# The real last lines of the boot that ended in the 26 Dec power cut, shortened.
POWER_CUT = [
    "2026-12-26T04:18:30+00:00 data-server weed[761]: I1226 04:18:30 LockRing: broadcasting",
    "2026-12-26T04:18:30+00:00 data-server weed[1108]: I1226 04:18:30 LockRing: received",
]
# An ssh logout mid-boot looks like a shutdown, but of the user's systemd, not PID 1.
LOGOUT = [("2026-12-25T19:57:03+00:00 data-server systemd[123800]: Reached target "
           "shutdown.target - Shutdown.")]
CLEAN = [
    "2026-12-20T10:00:01+00:00 data-server systemd[1]: Reached target shutdown.target - System Shutdown.",
    "2026-12-20T10:00:02+00:00 data-server systemd[1]: Shutting down.",
]
REBOOT = [("2026-12-20T10:00:00+00:00 data-server systemd[1]: Reached target reboot.target - "
           "System Reboot."), *CLEAN]


def kz(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=KZ_TZ)


def test_how_the_previous_boot_ended():
    assert how_it_stopped(POWER_CUT) == "power"
    assert how_it_stopped(POWER_CUT + LOGOUT) == "power"
    assert how_it_stopped(CLEAN) == "shutdown"
    assert how_it_stopped(REBOOT) == "reboot"


def test_back_after_the_power_cut(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "nightly-2026-12-26.done").write_text("0")  # finished before the cut
    went_down, came_back = journal_time(POWER_CUT[-1]), kz(29, 17, 39)
    assert went_down == kz(26, 9, 18) + timedelta(seconds=30)
    lost = lost_days(tmp_path, went_down, came_back)
    assert lost == [date(2026, 12, 27), date(2026, 12, 28)]
    text = boot_text("power", went_down, came_back, lost)
    assert "back after 3 d 8 h" in text and "power cut" in text
    assert "27 Dec, 28 Dec" in text


def test_problems_are_reported_when_they_start_and_end():
    p = Problem("S3 down.", "restart", "remote")
    assert changes({}, {"s3": p}) == ["🟠 iteka VM: S3 down.\nFix: restart\nNeeds: remote"]
    assert changes({"s3": "S3 down."}, {"s3": p}) == []  # still down: no repeat
    assert changes({"s3": "S3 down."}, {}) == ["✅ iteka VM: fixed: S3 down."]


def test_heartbeat_has_the_last_run_and_alive(tmp_path):
    (tmp_path / "state").mkdir()
    assert heartbeat_text(tmp_path, kz(29, 18, 15)) == "Alive: 2026-12-29 18:15"
    (tmp_path / "state" / "nightly-2026-12-28.done").write_text("1\n")
    (tmp_path / "state" / "nightly-2026-12-29.done").write_text("0\n")
    assert heartbeat_text(tmp_path, kz(29, 18, 15)) == (
        "Last finished run: 2026-12-29 (exit code 0). Alive: 2026-12-29 18:15")


BEAT = "Last finished run: 2026-12-26 (exit code 0). Alive: 2026-12-26 09:15"


def test_watcher_warns_about_a_silent_vm_every_6_hours():
    assert watch(BEAT, {}, kz(26, 9, 50)) == (None, {})  # 35 min: fine
    text, state = watch(BEAT, {}, kz(26, 10, 5))
    assert "silent since 26 Dec 09:15" in text and "someone at the VM" in text
    assert watch(BEAT, state, kz(26, 12))[0] is None  # already said
    assert "silent" in watch(BEAT, state, kz(26, 16, 10))[0]  # 6 h later: again


def test_watcher_forgets_the_outage_when_the_vm_is_back():
    _, state = watch(BEAT, {}, kz(26, 11))
    back = "Last finished run: 2026-12-29 (exit code 0). Alive: 2026-12-29 18:15"
    assert watch(back, state, kz(29, 18, 20)) == (None, {})


def test_watcher_reports_a_missing_run_once():
    beat = "Last finished run: 2026-12-28 (exit code 0). Alive: 2026-12-29 18:15"
    text, state = watch(beat, {}, kz(29, 18, 20))
    assert "run of 2026-12-29 has not finished" in text
    assert watch(beat, state, kz(29, 18, 50))[0] is None


def test_a_late_run_that_is_still_crawling_is_no_alarm():
    beat = "Last finished run: 2026-12-28 (exit code 0). Alive: 2026-12-29 18:15, crawling"
    assert watch(beat, {}, kz(29, 18, 20)) == (None, {})


def test_a_problem_seen_once_is_not_reported():
    ts = Problem("Tailscale is down.", "tailscale up", "someone")
    # Check 1, at boot, before Tailscale connected: only a suspect.
    found, suspects = confirm({}, [], {"tailscale": ts})
    assert found == {} and suspects == ["tailscale"]
    # Check 2, 3 minutes later: connected. Nothing was ever sent.
    found, suspects = confirm({}, suspects, {})
    assert found == {} and suspects == [] and changes({}, found) == []
    # A real outage: seen twice, reported once, and known from then on.
    found, suspects = confirm({}, ["tailscale"], {"tailscale": ts})
    assert found == {"tailscale": ts} and suspects == []
    assert confirm({"tailscale": ts.what}, [], {"tailscale": ts})[0] == {"tailscale": ts}
