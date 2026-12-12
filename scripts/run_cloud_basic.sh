#!/usr/bin/env bash
# Execute only on an ephemeral Linux runner with a private temporary directory.
# No feed content or service credentials are sent to a model API.
set -euo pipefail
export NO_PROXY="127.0.0.1,localhost,${NO_PROXY:-}"
export no_proxy="$NO_PROXY"
: "${RUNNER_TEMP:?}" "${REPORT_DATE:?}" "${MODEL_SHA256:?}"
model="$RUNNER_TEMP/visionhub-model/Qwen3-4B-Q4_K_M.gguf"
runtime="$(mktemp -d "$RUNNER_TEMP/visionhub-llama.XXXXXX")"
engine="llama-b13171-bin-ubuntu-x64.tar.gz"
engine_sha=9dfd06783e12d2d03db426fa77497f380acea847b8b3ce1c24b9d6b11b401e9b
revision=bc640142c66e1fdd12af0bd68f40445458f3869b
mkdir -p "$(dirname "$model")" logs/auto_collect
diagnostic="logs/auto_collect/daily_quality_$REPORT_DATE.json"

# Retain a classified failure even if startup fails before the Python pipeline.
failure() {
    printf '{"status":"failed","date":"%s","failure_reason":"%s"}\n' "$REPORT_DATE" "$1" > "$diagnostic"
    echo "::error::Basic edition failed ($1). See the runner log."
    exit 1
}

download() {
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
        --retry 2 --retry-all-errors --connect-timeout 20 --max-time 360 --retry-max-time 480 \
        --output "$2" "$1"
}

matches() {
    test -f "$2" && printf '%s  %s\n' "$1" "$2" | sha256sum --check --status
}

if ! matches "$MODEL_SHA256" "$model"; then
    download "https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/$revision/Qwen3-4B-Q4_K_M.gguf" \
        "$model.partial" || failure network_error
    matches "$MODEL_SHA256" "$model.partial" || failure model_digest_mismatch
    mv "$model.partial" "$model"
fi
download "https://github.com/ggml-org/llama.cpp/releases/download/b13171/$engine" \
    "$runtime/$engine" || failure network_error
matches "$engine_sha" "$runtime/$engine" || failure runtime_digest_mismatch
tar -xzf "$runtime/$engine" -C "$runtime" --no-same-owner
"$runtime/llama-b13171/llama-server" --host 127.0.0.1 --port 18089 \
    --model "$model" --alias Qwen3-4B-Q4_K_M --ctx-size 4096 --parallel 1 \
    --threads 4 --reasoning off --no-webui --offline > "$runtime/server.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || :; wait "$pid" 2>/dev/null || :' EXIT

ready=false
for _ in {1..90}; do
    if ! kill -0 "$pid" 2>/dev/null; then break; fi
    if curl -fs --max-time 2 http://127.0.0.1:18089/health >/dev/null; then
        ready=true
        break
    fi
    sleep 1
done
if [[ "$ready" != true ]]; then
    tail -n 15 "$runtime/server.log"
    failure model_startup_failed
fi
python -m src.auto_collect.provider_preflight --provider llama_cpp --probe \
    --output logs/auto_collect/provider_preflight.json || failure provider_probe_failed
args=()
if [[ "${QUALITY_ONLY:-false}" == true ]]; then args+=(--quality-only); fi
python -m src.auto_collect.main --provider llama_cpp --edition basic --date "$REPORT_DATE" "${args[@]}"
