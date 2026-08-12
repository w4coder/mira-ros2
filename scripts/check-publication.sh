#!/usr/bin/env bash

set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd -- "${ROOT}"
failed=0

pass() { printf '✓ %s\n' "$*"; }
fail() { printf '✗ %s\n' "$*" >&2; failed=1; }

for file in README.md LICENSE NOTICE CONTRIBUTING.md CODE_OF_CONDUCT.md SECURITY.md .env.example; do
  [[ -s "${file}" ]] && pass "${file}" || fail "${file} absent"
done

for forbidden in .env memory_vault memory_index build install log ui-next/node_modules ui-next/.next; do
  if git rev-parse --is-inside-work-tree >/dev/null 2>&1 \
      && git ls-files --error-unmatch "${forbidden}" >/dev/null 2>&1; then
    fail "${forbidden} est suivi par Git"
  else
    pass "${forbidden} n'est pas suivi par Git"
  fi
done

if rg -n --hidden \
  -g '!build/**' -g '!install/**' -g '!log/**' -g '!ui-next/.next/**' \
  -g '!ui-next/node_modules/**' -g '!.venv*/**' -g '!memory_vault/**' \
  -g '!memory_index/**' -g '!scripts/check-publication.sh' \
  '(BEGIN (RSA|OPENSSH|EC|DSA) PRIVATE KEY|ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16})' .; then
  fail 'secret potentiel détecté'
else
  pass 'aucun motif de secret évident dans les fichiers publiables'
fi

if rg -n "/home/[A-Za-z0-9._-]+" src scripts ui-next \
  -g '!scripts/check-publication.sh'; then
  fail 'chemin personnel codé en dur détecté'
else
  pass 'aucun chemin personnel codé en dur dans le produit'
fi

if rg -n -i \
  -g '!scripts/check-publication.sh' \
  'audio2face|audio.?to.?face|blender|chatterbox|piper|MIRA_VOICE_MODEL|MIRA_PIPER|fish.?audio|FISH_AUDIO|NGC_API_KEY|MIRA_TTS_ENGINE|viseme_bank|viseme_shapes|arkit' \
  README.md NOTICE THIRD_PARTY.md SECURITY.md .env.example requirements.txt src scripts ui-next bench docs; then
  fail 'référence à une intégration abandonnée détectée'
else
  pass 'aucune intégration abandonnée dans les fichiers publiables'
fi

if command -v gitleaks >/dev/null 2>&1 && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  gitleaks git --redact --no-banner . || failed=1
else
  printf '! gitleaks ou historique Git indisponible ; contrôle historique non exécuté\n'
fi

exit "${failed}"
