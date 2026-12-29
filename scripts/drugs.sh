#!/usr/bin/env bash
# Drug pages (price per pharmacy), after the nightly crawl. See iteka/drugs.py.
#
# iteka-drugs.timer starts this every hour. It does nothing unless the night's
# crawl is finished, today's drug pages are not, and nothing else is crawling.
# So it starts by itself when the night ends, and resumes after a crash.
#
# Its own job, not a step in nightly.sh: the daily price snapshot must not wait
# for it or fail with it. Same lock as nightly.sh: never two crawls at once.
#
# Logs: journalctl -u iteka-drugs -n 50

set -uo pipefail

cd "$(dirname "$0")/.."
UV="${UV:-$HOME/.local/bin/uv}"
py() { "$UV" run --no-dev python -m "$@"; }

mkdir -p data/state
exec 9>data/state/nightly.lock
flock -n 9 || { echo "drugs: another crawl is running"; exit 0; }

# Crawl day, as in nightly.sh: before 03:00 it is still yesterday, so a night
# that ends after midnight still gets its drug pages.
kz() { TZ=Asia/Almaty date "$@"; }
DT="$(kz -d "3 hours ago" +%F)"
export ITEKA_DT="$DT" ITEKA_CITY=astana
DONE="data/state/drugs-$DT.done"
NIGHT="data/state/nightly-$DT.done"

if [ -e "$DONE" ]; then
    code="$(cat "$DONE")"
    echo "drugs: dt=$DT already finished (exit code $code)"
    exit "${code:-0}"  # a bad day stays red in systemctl
fi
[ -e "$NIGHT" ] || { echo "drugs: waiting for tonight's crawl to finish"; exit 0; }
[ "$(cat "$NIGHT")" = 2 ] && { echo "drugs: the site stopped us today, not crawling"; exit 0; }

# A bug that always crashes must not hit the site every hour.
ATTEMPTS="data/state/drugs-$DT.attempts"
attempt=$(( $(cat "$ATTEMPTS" 2>/dev/null || echo 0) + 1 ))
[ "$attempt" -gt 10 ] && { echo "drugs: giving up after 10 attempts"; exit 1; }
echo "$attempt" > "$ATTEMPTS"

echo "drugs: dt=$DT, attempt $attempt, commit $(git rev-parse --short HEAD)"
py iteka.drugs "$@"
code=$?
echo "drugs: crawl exit code $code"
# A block is final for today, even if the upload below fails.
[ "$code" -eq 2 ] && echo 2 > "$DONE"

py iteka.storage upload --dt "$DT"
upload=$?
echo "drugs: upload exit code $upload"
[ "$upload" -ne 0 ] && exit "$upload"  # not done: retried within the hour

# Tables and photos. Raw is safe by now; a failure here is reported, and can be
# repaired later with the same commands.
problems=""
if py iteka.tables --dt "$DT"; then
    for layer in pharmacies offers history drug_info leaflets; do
        [ -d "data/silver/$layer/dt=$DT" ] || continue
        py iteka.storage upload --dt "$DT" --layer "silver/$layer" || problems=" (table upload failed)"
    done
    py iteka.finder || problems="$problems (finder page failed)"
    if [ "$code" -lt 2 ]; then
        py iteka.photos --max 500 && py iteka.storage upload --layer images ||
            problems="$problems (photos failed)"
    fi
else
    problems=" (TABLES FAILED)"
fi

pages=$(find "data/raw/dt=$DT/city=$ITEKA_CITY/drugs" -name "page=*.html.gz" 2>/dev/null | wc -l)
visited=$(find "data/raw/dt=$DT/city=$ITEKA_CITY/drugs" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)
case $code in
    0 | 1) echo "$code" > "$DONE"; text="finished" ;;
    2) text="STOPPED: the site blocked us" ;;
    3) echo "drugs: the site isn't answering, will retry within the hour"; exit 3 ;;
    *) echo "drugs: crashed, will retry"; exit "$code" ;;
esac
py iteka.notify send "iteka drug pages $DT: $text, $visited drugs, $pages pages, $(ls data/images 2>/dev/null | grep -vc "^index$") photos in total$problems"
exit "$code"
