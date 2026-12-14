#!/usr/bin/env bash
# Nightly job: crawl tonight's cities one after another; after each, upload
# the raw pages, build its silver cards.parquet and upload that too.
#
# Run by systemd (iteka-nightly.service) on the data VM. Logs go to journald:
#   journalctl -u iteka-nightly -n 100
#
# Tonight's cities come from src/iteka/cities.py: Astana every night, the
# other 24 cities once a week each. Cities run one after another, never in
# parallel: one request at a time to the site, whatever the city.
#
# Why a wrapper script instead of putting the commands in the unit file:
# - the upload must run even when a crawl finished with gaps (exit 1), so a
#   partial day is still saved; it runs after each city, so a long night that
#   breaks late still has the earlier cities in S3;
# - the date is fixed once, at the start (runs start at 03:00 KZ and end well
#   before midnight, so every city of the night lands in the same dt= folder).
#
# Exit code = the worst crawl code of the night (0 clean, 1 gaps, 2 stopped),
# or the upload's if an upload failed, so `systemctl status` shows a bad night
# in red. A stop (2: blocked, CAPTCHA, too many errors) ends the whole night:
# the site wants us gone, not just from one city.
#
# After a crash: the timer starts this script at every boot too. A finished
# night leaves data/state/nightly-DT.done, and then there is nothing to do. No
# such file: the same cities run again, and pages already on disk are not
# fetched again, so the night continues where it broke. A blocked night (2)
# also counts as finished: a reboot must not be a way around a block.
#
# By hand: CITIES="almaty" scripts/nightly.sh --max-categories 1
# With CITIES or arguments it ignores and does not write the .done file.

set -uo pipefail  # no -e: we want to reach the upload even if a crawl fails

cd "$(dirname "$0")/.."
UV="${UV:-$HOME/.local/bin/uv}"
py() { "$UV" run --no-dev python -m "$@"; }

# One run at a time, whoever starts it: two would double the load on the site.
# A second run waits for the first; the lock goes away when the process ends.
mkdir -p data/state
exec 9>data/state/nightly.lock
flock 9

# Kazakhstan local date (UTC+5), fixed for the whole night: ITEKA_DT tells the
# crawlers to use it even if the run passes midnight.
kz() { TZ=Asia/Almaty date "$@"; }
DT="$(kz +%F)"
export ITEKA_DT="$DT"

manual=0
if [ -n "${CITIES:-}" ] || [ $# -gt 0 ]; then manual=1; fi
DONE="data/state/nightly-$DT.done"
if [ "$manual" -eq 0 ]; then
    if [ -e "$DONE" ]; then
        echo "nightly: dt=$DT already finished, nothing to do"
        exit 0
    fi
    if [ "$(kz +%-H)" -lt 3 ]; then
        echo "nightly: before 03:00, the timer will start tonight's run"
        exit 0
    fi
fi

CITIES="${CITIES:-$(py iteka.cities --dt "$DT")}"
if [ -z "$CITIES" ]; then
    echo "nightly: no city list, giving up"
    exit 1
fi
DAILY="astana"
echo "nightly: dt=$DT, commit $(git rev-parse --short HEAD), cities: $CITIES"

worst=0
for city in $CITIES; do
    # A run resumed late in the day must not eat into the next one. Cities left
    # out here are picked up by Sunday's catch-up night.
    if [ "$(kz +%F)" != "$DT" ]; then
        echo "nightly: past midnight, skipping $city and the cities after it"
        [ "$worst" -lt 1 ] && worst=1
        break
    fi

    export ITEKA_CITY="$city"

    py iteka.snapshot "$@"
    crawl=$?
    echo "nightly: $city crawl exit code $crawl"
    [ "$crawl" -gt "$worst" ] && worst=$crawl

    # Pharmacy directory: weekly. Rotated cities are visited once a week
    # anyway, so every visit; Astana on Mondays; any city with none yet now.
    # Its exit code is only logged: a missing directory must not mark the
    # night's price data as failed.
    if [ "$crawl" -ne 2 ] && { [ "$city" != "$DAILY" ] ||
            [ "$(kz -d "$DT" +%u)" = 1 ] ||
            ! compgen -G "data/raw/dt=*/city=$city/pharmacies" >/dev/null; }; then
        py iteka.pharmacies
        echo "nightly: $city pharmacies exit code $?"
    fi

    # Upload whatever was saved, even after a stop: those pages are real.
    # Files already in S3 are skipped, so uploading after each city is cheap.
    if [ -d "data/raw/dt=$DT" ]; then
        py iteka.storage upload --dt "$DT"
        upload=$?
        echo "nightly: $city upload exit code $upload"
        [ "$upload" -ne 0 ] && exit "$upload"
    fi

    # Silver: parse this city's pages into cards.parquet and upload it.
    # Runs after the raw upload, so a parser crash never costs raw data; a
    # crash marks the night as 1 (red in systemctl) because it usually means
    # the site's layout changed. Silver is rebuilt from raw, so it is always
    # overwritten, in S3 too.
    if compgen -G "data/raw/dt=$DT/city=$city/category=*" >/dev/null; then
        if py iteka.silver --dt "$DT"; then
            py iteka.storage upload --dt "$DT" --layer silver/cards
            echo "nightly: $city silver upload exit code $?"
        else
            echo "nightly: $city silver build FAILED, raw is safe in S3"
            [ "$worst" -lt 1 ] && worst=1
        fi
    fi

    if [ "$crawl" -eq 2 ]; then
        echo "nightly: stopped in $city, skipping the remaining cities"
        break
    fi
done

[ "$manual" -eq 0 ] && echo "$worst" > "$DONE"
exit "$worst"
