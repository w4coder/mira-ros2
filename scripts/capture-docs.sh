#!/usr/bin/env bash

set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ASSET_DIR="${ROOT}/docs/assets"
SESSION="mira-docs"
PORT="${PORT:-3000}"
MIRA_WS_PORT="${MIRA_WS_PORT:-8765}"
mkdir -p -- "${ASSET_DIR}"

python_bin="${MIRA_PYTHON:-python3}"
"${python_bin}" "${ROOT}/scripts/demo_bridge.py" &
bridge_pid=$!
npm --prefix "${ROOT}/ui-next" run dev -- --hostname 127.0.0.1 --port "${PORT}" &
ui_pid=$!

cleanup() {
  agent-browser --session "${SESSION}" close >/dev/null 2>&1 || true
  kill "${ui_pid}" "${bridge_pid}" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

for _ in $(seq 1 60); do
  curl --silent --fail "http://127.0.0.1:${PORT}/" >/dev/null && break
  sleep 0.5
done

if command -v agent-browser >/dev/null 2>&1; then
  agent-browser --session "${SESSION}" open "http://127.0.0.1:${PORT}/"
  agent-browser --session "${SESSION}" wait 2300
  agent-browser --session "${SESSION}" screenshot "${ASSET_DIR}/mira-listening.png"
  agent-browser --session "${SESSION}" wait 2600
  agent-browser --session "${SESSION}" screenshot "${ASSET_DIR}/mira-speaking.png"
  agent-browser --session "${SESSION}" wait 3800
  agent-browser --session "${SESSION}" screenshot "${ASSET_DIR}/mira-conversation.png"
  agent-browser --session "${SESSION}" find text "Mémoire" click
  agent-browser --session "${SESSION}" wait 700
  agent-browser --session "${SESSION}" screenshot "${ASSET_DIR}/mira-memory.png"

  agent-browser --session "${SESSION}" open "http://127.0.0.1:${PORT}/"
  agent-browser --session "${SESSION}" record start "${ASSET_DIR}/mira-use-case.webm"
  agent-browser --session "${SESSION}" wait 9000
  agent-browser --session "${SESSION}" record stop
else
  MIRA_CAPTURE_URL="http://127.0.0.1:${PORT}/" "${python_bin}" \
    "${ROOT}/scripts/capture_browser.py"
fi

printf 'Médias créés dans %s\n' "${ASSET_DIR}"
