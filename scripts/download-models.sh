#!/usr/bin/env bash

set -Eeuo pipefail

MIRA_DATA_DIR="${MIRA_DATA_DIR:-${HOME}/.local/share/mira}"
MIRA_PYTHON="${MIRA_PYTHON:-python3}"
export HF_HOME="${HF_HOME:-${MIRA_DATA_DIR}/models/huggingface}"
export MIRA_POCKET_LANGUAGE="${MIRA_POCKET_LANGUAGE:-french_24l}"
export MIRA_POCKET_VOICE="${MIRA_POCKET_VOICE:-estelle}"
export MIRA_POCKET_THREADS="${MIRA_POCKET_THREADS:-2}"
export MIRA_POCKET_TEMPERATURE="${MIRA_POCKET_TEMPERATURE:-0.7}"

mkdir -p -- "${HF_HOME}"

"${MIRA_PYTHON}" "$(dirname -- "${BASH_SOURCE[0]}")/prefetch_pocket_tts.py"

printf '\nPocket TTS (%s/%s) est prêt.\n' \
  "${MIRA_POCKET_LANGUAGE}" "${MIRA_POCKET_VOICE}"
printf 'Cache Hugging Face : %s.\n' "${HF_HOME}"
