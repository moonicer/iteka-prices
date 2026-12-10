#!/usr/bin/env bash
# Nightly job: crawl today's snapshot, then upload it to S3.
#
# Run by systemd (iteka-nightly.service) on the data VM. Logs go to journald:
#   journalctl -u iteka-nightly -n 100
#
# Why a wrapper script instead of putting both commands in the unit file:
# - the upload must run even when the crawl finished with gaps (exit 1),
#   so a partial day is still saved;
# - the date is fixed once, at the start, so the upload targets the same
#   dt= folder the crawl wrote to, even if the run goes past midnight.
#
# Exit code = the crawl's code (0 clean, 1 gaps, 2 stopped), or the upload's
# if the upload failed, so `systemctl status` shows a failed run in red.

set -uo pipefail  # no -e: we want to reach the upload even if the crawl fails

cd "$(dirname "$0")/.."
UV="${UV:-$HOME/.local/bin/uv}"

# Same date the crawler uses: Kazakhstan local date (UTC+5).
DT="$(TZ=Asia/Almaty date +%F)"
echo "nightly: dt=$DT, commit $(git rev-parse --short HEAD)"

"$UV" run --no-dev python -m iteka.snapshot "$@"
crawl=$?
echo "nightly: crawl exit code $crawl"

# Pharmacy directory: weekly (Mondays, KZ time), or now if we have none yet.
# After the price crawl, never in parallel: one request at a time to the site.
# Its exit code is only logged: a missing directory week must not mark the
# night's price data as failed. Skipped if the crawl was stopped (exit 2).
if [ "$crawl" -ne 2 ] && { [ "$(TZ=Asia/Almaty date +%u)" = 1 ] ||
        ! compgen -G "data/raw/dt=*/city=*/pharmacies" >/dev/null; }; then
    "$UV" run --no-dev python -m iteka.pharmacies
    echo "nightly: pharmacies exit code $?"
fi

# Upload whatever was saved, even after a stop (exit 2): those pages are real.
if [ -d "data/raw/dt=$DT" ]; then
    "$UV" run --no-dev python -m iteka.storage upload --dt "$DT"
    upload=$?
    echo "nightly: upload exit code $upload"
    [ "$upload" -ne 0 ] && exit "$upload"
else
    echo "nightly: nothing saved for dt=$DT, skipping upload"
fi

exit "$crawl"
