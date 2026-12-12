#!/bin/bash
# Daily AI News Auto-Collector + Weekly/Monthly Reports
#
# Role: optional local extended edition. Reuse the basic edition when the
# 05:53 JST workflow has completed. Otherwise generate the full edition locally.
#
# crontab entries:
#   0 23 * * *   daily collection (08:00 JST, UTC crontab)
#   30 22 * * 0  weekly report (Sunday 7:30 AM JST)
#   0 23 1 * *   monthly report (1st of month 8:00 AM JST)

set -eo pipefail
export TZ=Asia/Tokyo
export NO_PROXY="127.0.0.1,localhost,${NO_PROXY:-}"
export no_proxy="$NO_PROXY"
export OLLAMA_BASE_URL=http://127.0.0.1:11434

PROJECT_DIR="/mnt/c/develop/ai-news-site"
LOG_DIR="${PROJECT_DIR}/logs/auto_collect"
LOG_FILE="${LOG_DIR}/$(date +%Y%m%d).log"

mkdir -p "$LOG_DIR"

# Ensure Ollama is running. 127.0.0.1 avoids a localhost -> [::1] relay.
_ollama_origin="${OLLAMA_BASE_URL:-${OLLAMA_HOST:-http://127.0.0.1:11434}}"
case "${_ollama_origin}" in
    http://*|https://*) ;;
    *) _ollama_origin="http://${_ollama_origin}" ;;
esac
_ollama_origin="${_ollama_origin%/}"
if ! curl -s "${_ollama_origin}/api/tags" > /dev/null 2>&1; then
    echo "$(date): Starting Ollama..." >> "$LOG_FILE"
    OLLAMA_HOST=127.0.0.1:11434 nohup ollama serve >> /tmp/ollama.log 2>&1 &
    sleep 5
fi

cd "$PROJECT_DIR"

# Pull Cloud's commit before regenerating. Without this, the local push
# below would be rejected as non-fast-forward whenever Cloud already ran.
git pull --rebase --autostash >> "$LOG_FILE" 2>&1 || {
    echo "$(date): git pull failed — aborting to avoid divergent push" >> "$LOG_FILE"
    exit 1
}

case "${1:-daily}" in
    daily)
        echo "$(date): Starting daily collection (override)" >> "$LOG_FILE"
        report_date="$(date +%F)"
        result="$(mktemp)"
        trap 'rm -f "$result"' EXIT
        python3 -m src.auto_collect.main --force --edition extended --date "$report_date" \
            2>&1 | tee "$result" >> "$LOG_FILE"
        if grep -q '^PUBLICATION_SUPERSEDED: ' "$result"; then exit 0; fi
        echo "$(date): Daily collection complete" >> "$LOG_FILE"

        # Publish exactly the same validated bundle as Cloud and Windows.
        # set -e propagates a rejected/racing push; never claim success after it.
        python3 scripts/publish_daily_report.py \
            --repo . --date "$report_date" --edition extended \
            --message "chore(report): local override $report_date" \
            --require-quality --push 2>&1 | tee "$result" >> "$LOG_FILE"
        if grep -q '^PUBLICATION_SUPERSEDED: ' "$result"; then exit 0; fi
        echo "$(date): Pushed validated local override" >> "$LOG_FILE"
        ;;
    weekly)
        echo "$(date): Generating weekly report" >> "$LOG_FILE"
        python3 -c "from src.auto_collect.report_generator import generate_weekly_report; generate_weekly_report()" >> "$LOG_FILE" 2>&1
        echo "$(date): Weekly report complete" >> "$LOG_FILE"
        ;;
    monthly)
        echo "$(date): Generating monthly report" >> "$LOG_FILE"
        python3 -c "from src.auto_collect.report_generator import generate_monthly_report; generate_monthly_report()" >> "$LOG_FILE" 2>&1
        echo "$(date): Monthly report complete" >> "$LOG_FILE"
        ;;
esac
