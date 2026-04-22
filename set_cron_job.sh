#!/bin/bash
# set_cron_job.sh — install/update/remove the paper-bot cron entry.
#
# Entries are tagged with a trailing `# <name>` comment so this script can find
# and rewrite its own line without touching any other cron jobs you have.
#
# Usage
#   ./set_cron_job.sh --minutes 10                       # every 10 min
#   ./set_cron_job.sh --hours 2                          # every 2 hours
#   ./set_cron_job.sh --hours 1 --minutes 15             # every 1h15m
#   ./set_cron_job.sh --daily-at 08:30                   # once a day at 08:30
#   ./set_cron_job.sh --name my-bot --minutes 30         # custom tag name
#   ./set_cron_job.sh --remove                           # remove the default entry
#   ./set_cron_job.sh --remove --name my-bot             # remove a custom-named one
#
# Cron can express "every X minutes" cleanly only when X divides 60, and
# "every X hours" only when X divides 24. For any other interval we fall back
# to a minute list covering the next 24h, which is as close as cron gets.

set -eu

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
DEFAULT_NAME="slack-bot-de-ridder"
DEFAULT_COMMAND="cd $SCRIPT_DIR && $SCRIPT_DIR/.venv/bin/python $SCRIPT_DIR/run.py >> $SCRIPT_DIR/logs/cron.log 2>&1"

NAME="$DEFAULT_NAME"
MINUTES=""
HOURS=""
DAILY_AT=""
COMMAND="$DEFAULT_COMMAND"
REMOVE=0

print_usage() {
    sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
}

# --- parse args ---
while [[ $# -gt 0 ]]; do
    case "$1" in
        --minutes|-m)    MINUTES="${2:-}"; shift 2 ;;
        --hours|-H)      HOURS="${2:-}"; shift 2 ;;
        --daily-at)      DAILY_AT="${2:-}"; shift 2 ;;
        --name|-n)       NAME="${2:-}"; shift 2 ;;
        --command|-c)    COMMAND="${2:-}"; shift 2 ;;
        --remove)        REMOVE=1; shift ;;
        -h|--help)       print_usage; exit 0 ;;
        *)               echo "Unknown arg: $1" >&2; print_usage; exit 2 ;;
    esac
done

MINUTES="${MINUTES:-0}"
HOURS="${HOURS:-0}"
TAG_SUFFIX="# ${NAME}"

# --- helper: read current crontab, drop our tagged line, return the rest ---
current_without_ours() {
    (crontab -l 2>/dev/null || true) | grep -v -F "$TAG_SUFFIX" || true
}

# --- remove path ---
if [[ $REMOVE -eq 1 ]]; then
    current_without_ours | crontab -
    echo "Removed cron job tagged \"$NAME\" (if it existed)."
    echo
    echo "Current crontab for $(whoami):"
    crontab -l 2>/dev/null || echo "  (empty)"
    exit 0
fi

# --- build the cron timing expression ---
# Either --daily-at, or --minutes / --hours as an interval.
if [[ -n "$DAILY_AT" ]]; then
    if [[ ! "$DAILY_AT" =~ ^([01]?[0-9]|2[0-3]):([0-5][0-9])$ ]]; then
        echo "--daily-at expects HH:MM (24h), got: $DAILY_AT" >&2
        exit 2
    fi
    HH="${DAILY_AT%%:*}"
    MM="${DAILY_AT##*:}"
    CRON_TIME="${MM#0} ${HH#0} * * *"
else
    # Validate numeric
    if [[ ! "$MINUTES" =~ ^[0-9]+$ ]] || [[ ! "$HOURS" =~ ^[0-9]+$ ]]; then
        echo "--minutes/--hours must be integers" >&2
        exit 2
    fi
    TOTAL_MIN=$(( HOURS * 60 + MINUTES ))
    if [[ $TOTAL_MIN -le 0 ]]; then
        echo "Interval must be > 0. Pass --minutes, --hours, or --daily-at." >&2
        exit 2
    fi

    if [[ $TOTAL_MIN -lt 60 ]]; then
        # "every N minutes" — only clean when 60 % N == 0
        if (( 60 % TOTAL_MIN == 0 )); then
            CRON_TIME="*/$TOTAL_MIN * * * *"
        else
            # Build a minute list that's as close as cron can get
            echo "Note: $TOTAL_MIN min doesn't divide 60; approximating with a minute list." >&2
            LIST=$(python3 -c "print(','.join(str(i) for i in range(0, 60, $TOTAL_MIN)))" 2>/dev/null \
                || awk -v step=$TOTAL_MIN 'BEGIN{for(i=0;i<60;i+=step){printf (i?",":"")"%d",i} print""}')
            CRON_TIME="$LIST * * * *"
        fi
    elif (( TOTAL_MIN % 60 == 0 )); then
        H=$(( TOTAL_MIN / 60 ))
        if (( H == 24 )); then
            CRON_TIME="0 0 * * *"
        elif (( 24 % H == 0 )); then
            CRON_TIME="0 */$H * * *"
        else
            echo "Note: $H hrs doesn't divide 24; approximating with an hour list." >&2
            LIST=$(awk -v step=$H 'BEGIN{for(i=0;i<24;i+=step){printf (i?",":"")"%d",i} print""}')
            CRON_TIME="0 $LIST * * *"
        fi
    else
        # Mixed interval (e.g., 75 min) can't be expressed exactly by cron —
        # emitting a minute/hour list would fire the cross product, not the
        # intended sequence. Refuse cleanly with suggestions.
        echo "Error: cron cannot express 'every $TOTAL_MIN minutes' exactly." >&2
        echo "       Pick an interval that divides 60 min or 24 hr, e.g.:" >&2
        echo "         --minutes 1,2,3,4,5,6,10,12,15,20,30,60" >&2
        echo "         --hours   1,2,3,4,6,8,12,24" >&2
        echo "       Or run once per day with: --daily-at HH:MM" >&2
        exit 2
    fi
fi

CRON_LINE="$CRON_TIME $COMMAND $TAG_SUFFIX"

# --- install ---
(current_without_ours; echo "$CRON_LINE") | crontab -

echo "Installed cron entry:"
echo "  $CRON_LINE"
echo
echo "Current crontab for $(whoami):"
crontab -l
