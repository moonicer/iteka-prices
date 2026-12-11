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
# For a test run: CITIES="almaty" scripts/nightly.sh --max-categories 1

set -uo pipefail  # no -e: we want to reach the upload even if a crawl fails

cd "$(dirname "$0")/.."
UV="${UV:-$HOME/.local/bin/uv}"
py() { "$UV" run --no-dev python -m "$@"; }

# Same date the crawler uses: Kazakhstan local date (UTC+5).
DT="$(TZ=Asia/Almaty date +%F)"
CITIES="${CITIES:-$(py iteka.cities)}"
DAILY="astana"
echo "nightly: dt=$DT, commit $(git rev-parse --short HEAD), cities: $CITIES"

worst=0
for city in $CITIES; do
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
            [ "$(TZ=Asia/Almaty date +%u)" = 1 ] ||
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

exit "$worst"
