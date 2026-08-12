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
video_with_audio=""
speech_wav="${ASSET_DIR}/mira-demo-agent.wav"
speech_source="${MIRA_DEMO_AUDIO_FILE:-${speech_wav}}"

cleanup() {
  agent-browser --session "${SESSION}" close >/dev/null 2>&1 || true
  kill "${ui_pid}" "${bridge_pid}" >/dev/null 2>&1 || true
  [[ -z "${video_with_audio}" ]] || rm -f -- "${video_with_audio}"
  [[ "${speech_source}" != "${speech_wav}" ]] || rm -f -- "${speech_wav}"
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
  agent-browser --session "${SESSION}" wait 17000
  agent-browser --session "${SESSION}" record stop
else
  MIRA_CAPTURE_URL="http://127.0.0.1:${PORT}/" "${python_bin}" \
    "${ROOT}/scripts/capture_browser.py"
fi

# Les enregistrements du navigateur sont en WebM/VP9. GitHub et Safari les
# prévisualisent de façon inégale : publier un MP4/H.264 et un GIF cliquable.
if [[ -f "${ASSET_DIR}/mira-use-case.webm" ]] \
    && { [[ ! -f "${ASSET_DIR}/mira-use-case.mp4" ]] \
         || [[ "${ASSET_DIR}/mira-use-case.webm" -nt "${ASSET_DIR}/mira-use-case.mp4" ]]; }; then
  ffmpeg -y -loglevel error -i "${ASSET_DIR}/mira-use-case.webm" \
    -c:v libx264 -preset medium -crf 23 -pix_fmt yuv420p \
    -movflags +faststart -an "${ASSET_DIR}/mira-use-case.mp4"
  ffmpeg -y -loglevel error -i "${ASSET_DIR}/mira-use-case.webm" \
    -vf 'fps=10,scale=900:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer:bayer_scale=4' \
    -loop 0 "${ASSET_DIR}/mira-use-case-preview.gif"
fi

if [[ -z "${MIRA_DEMO_AUDIO_FILE:-}" ]]; then
  "${python_bin}" "${ROOT}/scripts/render_demo_audio.py" "${speech_wav}"
fi
[[ -s "${speech_source}" ]] || {
  printf 'Audio de démonstration introuvable : %s\n' "${speech_source}" >&2
  exit 1
}
speech_delay_ms="${MIRA_DEMO_SPEECH_DELAY_MS:-$(
  PYTHONPATH="${ROOT}/scripts" "${python_bin}" -c \
    'from demo_scenario import DEMO_SPEECH_START_SECONDS; print(round(DEMO_SPEECH_START_SECONDS * 1000))'
)}"
video_with_audio="$(mktemp --suffix=.mp4)"
ffmpeg -y -loglevel error \
  -i "${ASSET_DIR}/mira-use-case.mp4" -i "${speech_source}" \
  -filter_complex "[0:v]tpad=stop_mode=clone:stop_duration=2[video];[1:a]volume=-1.5dB,adelay=${speech_delay_ms}:all=1,apad=pad_dur=0.7[audio]" \
  -map '[video]' -map '[audio]' -c:v libx264 -preset medium -crf 23 \
  -pix_fmt yuv420p -c:a aac -b:a 128k \
  -shortest -movflags +faststart "${video_with_audio}"
mv -- "${video_with_audio}" "${ASSET_DIR}/mira-use-case.mp4"
video_with_audio=""
chmod 0644 "${ASSET_DIR}/mira-use-case.mp4"
[[ "${speech_source}" != "${speech_wav}" ]] || rm -f -- "${speech_wav}"

printf 'Médias créés dans %s\n' "${ASSET_DIR}"
