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
# - the date is fixed once, at the start: a crawl day runs from 03:00 to 03:00
#   KZ (iteka.cities.crawl_day), so a night that runs past midnight, or a retry
#   at 01:00, still lands in the dt= folder of the day it started.
#
# Catch-up: when the night is done and so are the drug pages (drugs.sh), the
# next start crawls the overdue cities (iteka.cities --catch-up), for example
# the ones a power cut skipped. It starts no city once the crawl day is over,
# so it delays the next day by at most one city; the rest wait for tomorrow's.
# Its own state file, nightly-DT.catchup: it never changes the night's result.
#
# Exit code = the worst crawl code of the night (0 clean, 1 gaps, 2 blocked,
# 3 site down), or the upload's if an upload failed, so `systemctl status`
# shows a bad night in red. A block (2: 403, 429, CAPTCHA) ends the whole day:
# the site wants us gone, not just from one city. Site down (3: timeouts or
# 5xx errors in a row) ends this attempt; the timer tries again in an hour.
#
# After a crash: the timer also starts this script at every boot and an hour
# after each run ends. A finished night leaves data/state/nightly-DT.done, and
# then there is nothing to do. No such file: the same cities run again, and
# pages already on disk are not fetched again, so the night continues where it
# broke. A blocked night (2)
# also counts as finished, at once: no retry may be a way around a block. A
# crawler that died is not finished, so the next start continues it, at most
# MAX_ATTEMPTS times a day: a bug that always crashes must not loop all day.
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

# Crawl day in Kazakhstan (UTC+5; before 03:00 it is still yesterday), fixed
# for the whole run: ITEKA_DT tells the crawlers to use it.
kz() { TZ=Asia/Almaty date "$@"; }
day_now() { kz -d "3 hours ago" +%F; }
DT="$(day_now)"
export ITEKA_DT="$DT"

manual=0
if [ -n "${CITIES:-}" ] || [ $# -gt 0 ]; then manual=1; fi
DONE="data/state/nightly-$DT.done"
CATCHUP="data/state/nightly-$DT.catchup"
DRUGS="data/state/drugs-$DT.done"
catchup=0
if [ "$manual" -eq 0 ] && [ -e "$DONE" ]; then
    # Same exit code as the run itself, so a bad night stays red.
    code="$(cat "$DONE")"
    if [ "$code" = 2 ] || [ -e "$CATCHUP" ] || [ ! -e "$DRUGS" ] ||
            [ "$(cat "$DRUGS")" = 2 ]; then
        echo "nightly: dt=$DT already finished (exit code $code), nothing to do"
        exit "${code:-0}"
    fi
    catchup=1
    manual=1  # from here on: no .done, no night report, no retry count
    ATTEMPTS="data/state/nightly-$DT.catchup-attempts"
    attempt=$(( $(cat "$ATTEMPTS" 2>/dev/null || echo 0) + 1 ))
    if [ "$attempt" -gt 5 ]; then
        echo "nightly: catch-up of dt=$DT still unfinished after 5 attempts, giving up"
        echo 1 > "$CATCHUP"
        exit 0
    fi
    echo "$attempt" > "$ATTEMPTS"
    CITIES="$(py iteka.cities --catch-up --dt "$DT")"
    if [ -z "$CITIES" ]; then
        echo "nightly: dt=$DT finished, no city is overdue"
        echo 0 > "$CATCHUP"
        exit 0
    fi
    echo "nightly: catch-up attempt $attempt"
fi
if [ "$manual" -eq 0 ]; then
    MAX_ATTEMPTS=10
    ATTEMPTS="data/state/nightly-$DT.attempts"
    attempt=$(( $(cat "$ATTEMPTS" 2>/dev/null || echo 0) + 1 ))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
        echo "nightly: dt=$DT still unfinished after $MAX_ATTEMPTS attempts, giving up"
        echo 1 > "$DONE"
        py iteka.notify night --dt "$DT" --code 1 --attempt "$MAX_ATTEMPTS"
        exit 1
    fi
    echo "$attempt" > "$ATTEMPTS"
    echo "nightly: attempt $attempt of $MAX_ATTEMPTS"

    # Telegram summary, however this script ends. An unfinished night is
    # reported once, not after each of its retries.
    report() {
        if [ -e "$DONE" ]; then
            py iteka.notify night --dt "$DT" --code "$(cat "$DONE")" --attempt "$attempt"
        elif [ "${worst:-0}" -eq 3 ] && [ "$(cat "$SITE_DOWN" 2>/dev/null)" != "$DT" ]; then
            # Once a day, not every hour while the site stays down.
            echo "$DT" > "$SITE_DOWN"
            py iteka.notify night --dt "$DT" --code 3 --attempt "$attempt"
        elif [ "$attempt" -eq 1 ]; then
            py iteka.notify night --dt "$DT"
        fi
    }
    SITE_DOWN="data/state/site-down-reported"
    trap report EXIT
fi

CITIES="${CITIES:-$(py iteka.cities --dt "$DT")}"
if [ -z "$CITIES" ]; then
    echo "nightly: no city list, giving up"
    exit 1
fi
DAILY="astana"
echo "nightly: dt=$DT, commit $(git rev-parse --short HEAD), cities: $CITIES"

finish() {  # $1 = exit code; after this, nothing restarts tonight's run
    [ "$manual" -eq 0 ] && echo "$1" > "$DONE"
}

worst=0
unfinished=0  # 1 = something died or failed that a retry can fix
for city in $CITIES; do
    # The catch-up gives way to the next crawl day; the night's own cities
    # always run to the end, however late.
    if [ "$catchup" -eq 1 ] && [ "$(day_now)" != "$DT" ]; then
        echo "nightly: crawl day $DT is over, $city and the rest wait for the next catch-up"
        break
    fi

    export ITEKA_CITY="$city"

    py iteka.snapshot "$@"
    crawl=$?
    echo "nightly: $city crawl exit code $crawl"

    # Pharmacy directory: weekly. Rotated cities are visited once a week
    # anyway, so every visit; Astana on Mondays; any city with none yet now.
    # Gaps here are only logged: a missing directory must not mark the night's
    # price data as failed. A block (2) counts like a block anywhere else.
    if [ "$crawl" -lt 2 ] && { [ "$city" != "$DAILY" ] ||
            [ "$(kz -d "$DT" +%u)" = 1 ] ||
            ! compgen -G "data/raw/dt=*/city=$city/pharmacies" >/dev/null; }; then
        py iteka.pharmacies
        pharmacies=$?
        echo "nightly: $city pharmacies exit code $pharmacies"
        # Locations for the maps. Rebuilt from raw any time: only logged.
        py iteka.tables --dt "$DT" &&
            py iteka.storage upload --dt "$DT" --layer silver/pharmacies
        echo "nightly: $city pharmacy table exit code $?"
        [ "$pharmacies" -ge 2 ] && crawl=$pharmacies
    fi

    [ "$crawl" -gt "$worst" ] && worst=$crawl
    if [ "$crawl" -eq 2 ]; then
        finish 2  # now, not at the end: the upload below may still fail
    elif [ "$crawl" -eq 3 ]; then
        echo "nightly: the site isn't answering, will retry in about an hour"
        unfinished=1
    elif { [ "$manual" -eq 0 ] || [ "$catchup" -eq 1 ]; } &&
            [ ! -e "data/raw/dt=$DT/city=$city/crawl.json" ]; then
        # crawl.json is written when a crawl reaches the end, gaps or not.
        echo "nightly: $city crawl did not reach the end, will retry"
        unfinished=1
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
            upload=$?
            echo "nightly: $city silver upload exit code $upload"
            [ "$upload" -ne 0 ] && unfinished=1
        else
            echo "nightly: $city silver build FAILED, raw is safe in S3"
            [ "$worst" -lt 1 ] && worst=1
        fi
    fi

    if [ "$crawl" -ge 2 ]; then
        echo "nightly: stopped in $city, skipping the remaining cities"
        break
    fi
done

if [ "$catchup" -eq 1 ]; then
    if [ "$worst" -ne 2 ] && [ "$unfinished" -eq 1 ]; then
        echo "nightly: catch-up of dt=$DT not finished, the timer will try again"
    else
        echo "$worst" > "$CATCHUP"
    fi
    # A day that ended mid-list leaves the rest overdue: tomorrow's catch-up.
    py iteka.notify send "iteka $DT catch-up: $CITIES, exit code $worst"
    exit "$worst"
fi

if [ "$worst" -ne 2 ] && [ "$unfinished" -eq 1 ]; then
    echo "nightly: dt=$DT not finished, the timer will try again in about an hour"
    [ "$worst" -eq 0 ] && worst=1
else
    finish "$worst"
fi

# Disk: delete raw pages older than 7 days, but only those S3 has with the same
# size (see iteka/storage.py prune_raw). Only logged: never fails the night.
if [ "$manual" -eq 0 ]; then
    py iteka.storage prune --keep-days 7
    echo "nightly: prune exit code $?"
fi
exit "$worst"
