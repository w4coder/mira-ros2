#!/usr/bin/env bash

set -Eeuo pipefail

MIRA_DATA_DIR="${MIRA_DATA_DIR:-${HOME}/.local/share/mira}"
MODEL_DIR="${MIRA_MODEL_DIR:-${MIRA_DATA_DIR}/models}"
VOICE="${MIRA_PIPER_VOICE:-fr_FR-upmc-medium}"
BASE_URL="${MIRA_PIPER_BASE_URL:-https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/upmc/medium}"

mkdir -p -- "${MODEL_DIR}"

download() {
  local url="$1"
  local destination="$2"
  if [[ -s "${destination}" ]]; then
    printf 'Déjà présent : %s\n' "${destination}"
    return
  fi
  printf 'Téléchargement : %s\n' "${destination}"
  curl --fail --location --retry 3 --output "${destination}.part" "${url}"
  mv -- "${destination}.part" "${destination}"
}

download "${BASE_URL}/${VOICE}.onnx" "${MODEL_DIR}/${VOICE}.onnx"
download "${BASE_URL}/${VOICE}.onnx.json" "${MODEL_DIR}/${VOICE}.onnx.json"

printf '\nVoix Piper installée dans %s.\n' "${MODEL_DIR}"
printf 'Vérifiez les conditions du modèle avant toute redistribution :\n'
printf 'https://huggingface.co/rhasspy/piper-voices/tree/main/fr/fr_FR/upmc/medium\n'
