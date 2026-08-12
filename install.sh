#!/usr/bin/env bash

# Installateur reproductible de Mira pour Ubuntu 22.04 / ROS 2 Humble.
# Usage local : ./install.sh
# Usage distant : curl -fsSL https://raw.githubusercontent.com/w4coder/mira-ros2/main/install.sh | bash

set -Eeuo pipefail

MIRA_REPOSITORY="${MIRA_REPOSITORY:-https://github.com/w4coder/mira-ros2.git}"
MIRA_INSTALL_ROOT="${MIRA_INSTALL_ROOT:-${HOME}/.local/share/mira}"
MIRA_SOURCE_DIR="${MIRA_SOURCE_DIR:-${MIRA_INSTALL_ROOT}/source}"
MIRA_NODE_VERSION="${MIRA_NODE_VERSION:-22.18.0}"
MIRA_SKIP_SYSTEM="${MIRA_SKIP_SYSTEM:-0}"
MIRA_SKIP_MODELS="${MIRA_SKIP_MODELS:-0}"
MIRA_DRY_RUN="${MIRA_DRY_RUN:-0}"

say() { printf '\n\033[1;36mMira · %s\033[0m\n' "$*"; }
die() { printf 'Erreur : %s\n' "$*" >&2; exit 1; }
run() {
  if [[ "${MIRA_DRY_RUN}" == "1" ]]; then
    printf '+ '
    printf '%q ' "$@"
    printf '\n'
  else
    "$@"
  fi
}

SCRIPT_FILE="${BASH_SOURCE[0]:-}"
if [[ -n "${SCRIPT_FILE}" && -f "${SCRIPT_FILE}" ]]; then
  SCRIPT_DIR="$(cd -- "$(dirname -- "${SCRIPT_FILE}")" && pwd)"
else
  SCRIPT_DIR=""
fi

if [[ -n "${SCRIPT_DIR}" && -f "${SCRIPT_DIR}/src/robot_msgs/package.xml" ]]; then
  MIRA_SOURCE_DIR="${SCRIPT_DIR}"
else
  say "Récupération du code"
  command -v git >/dev/null 2>&1 || die "git est nécessaire pour récupérer Mira."
  if [[ -d "${MIRA_SOURCE_DIR}/.git" ]]; then
    run git -C "${MIRA_SOURCE_DIR}" pull --ff-only
  elif [[ -e "${MIRA_SOURCE_DIR}" ]]; then
    die "${MIRA_SOURCE_DIR} existe déjà mais n'est pas un clone Git."
  else
    run mkdir -p -- "$(dirname -- "${MIRA_SOURCE_DIR}")"
    run git clone --depth 1 "${MIRA_REPOSITORY}" "${MIRA_SOURCE_DIR}"
  fi
fi

[[ -f "${MIRA_SOURCE_DIR}/src/robot_msgs/package.xml" || "${MIRA_DRY_RUN}" == "1" ]] \
  || die "Le dépôt ne ressemble pas à une distribution Mira."

if [[ "${MIRA_SKIP_SYSTEM}" != "1" ]]; then
  say "Dépendances système et ROS 2 Humble"
  command -v apt-get >/dev/null 2>&1 || die "Installation automatique prise en charge uniquement sur Ubuntu/Debian."
  command -v sudo >/dev/null 2>&1 || die "sudo est nécessaire pour installer les dépendances système."
  if [[ -f /etc/os-release ]]; then
    . /etc/os-release
    [[ "${ID:-}" == "ubuntu" && "${VERSION_CODENAME:-}" == "jammy" ]] \
      || die "L'installation automatique complète cible Ubuntu 22.04 (jammy). Utilisez MIRA_SKIP_SYSTEM=1 sur un système déjà préparé."
  fi

  run sudo apt-get update
  run sudo apt-get install -y curl git gnupg lsb-release software-properties-common ca-certificates
  run sudo add-apt-repository universe -y

  if [[ ! -f /usr/share/keyrings/ros-archive-keyring.gpg ]]; then
    if [[ "${MIRA_DRY_RUN}" == "1" ]]; then
      printf '+ installer la clé officielle packages.ros.org\n'
    else
      curl -fsSL https://raw.githubusercontent.com/ros/rosdistro/master/ros.key \
        | sudo gpg --dearmor -o /usr/share/keyrings/ros-archive-keyring.gpg
    fi
  fi
  if [[ ! -f /etc/apt/sources.list.d/ros2.list ]]; then
    ROS_CODENAME="$(. /etc/os-release && printf '%s' "${UBUNTU_CODENAME:-${VERSION_CODENAME}}")"
    ROS_ARCH="$(dpkg --print-architecture)"
    ROS_SOURCE="deb [arch=${ROS_ARCH} signed-by=/usr/share/keyrings/ros-archive-keyring.gpg] http://packages.ros.org/ros2/ubuntu ${ROS_CODENAME} main"
    if [[ "${MIRA_DRY_RUN}" == "1" ]]; then
      printf '+ créer /etc/apt/sources.list.d/ros2.list pour %s\n' "${ROS_CODENAME}"
    else
      printf '%s\n' "${ROS_SOURCE}" | sudo tee /etc/apt/sources.list.d/ros2.list >/dev/null
    fi
  fi

  run sudo apt-get update
  run sudo apt-get install -y \
    ros-humble-ros-base python3-colcon-common-extensions python3-rosdep \
    python3-venv python3-pip libportaudio2 portaudio19-dev espeak-ng ffmpeg
fi

say "Node.js ${MIRA_NODE_VERSION} isolé"
case "$(uname -m)" in
  x86_64) NODE_ARCH="x64" ;;
  aarch64|arm64) NODE_ARCH="arm64" ;;
  *) die "Architecture Node.js non prise en charge : $(uname -m)" ;;
esac
NODE_HOME="${MIRA_INSTALL_ROOT}/tools/node-v${MIRA_NODE_VERSION}-linux-${NODE_ARCH}"
if [[ ! -x "${NODE_HOME}/bin/node" ]]; then
  NODE_ARCHIVE="node-v${MIRA_NODE_VERSION}-linux-${NODE_ARCH}.tar.xz"
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf -- "${TMP_DIR}"' EXIT
  run curl --fail --location --retry 3 \
    --output "${TMP_DIR}/${NODE_ARCHIVE}" "https://nodejs.org/dist/v${MIRA_NODE_VERSION}/${NODE_ARCHIVE}"
  run curl --fail --location --retry 3 \
    --output "${TMP_DIR}/SHASUMS256.txt" "https://nodejs.org/dist/v${MIRA_NODE_VERSION}/SHASUMS256.txt"
  if [[ "${MIRA_DRY_RUN}" != "1" ]]; then
    (
      cd -- "${TMP_DIR}"
      grep " ${NODE_ARCHIVE}$" SHASUMS256.txt | sha256sum --check --strict
    )
  fi
  run mkdir -p -- "${MIRA_INSTALL_ROOT}/tools"
  run tar -xJf "${TMP_DIR}/${NODE_ARCHIVE}" -C "${MIRA_INSTALL_ROOT}/tools"
fi
export PATH="${NODE_HOME}/bin:${PATH}"

say "Environnement Python"
VENV_DIR="${MIRA_INSTALL_ROOT}/venv"
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  run python3 -m venv --system-site-packages "${VENV_DIR}"
fi
run "${VENV_DIR}/bin/python" -m pip install --upgrade pip wheel
# Pocket TTS est conçu pour fonctionner sur CPU. Installer PyTorch depuis
# l'index CPU évite de télécharger plusieurs gigaoctets de bibliothèques CUDA.
run "${VENV_DIR}/bin/python" -m pip install \
  --index-url https://download.pytorch.org/whl/cpu "torch>=2.5,<3"
run "${VENV_DIR}/bin/python" -m pip install -r "${MIRA_SOURCE_DIR}/requirements.txt"

say "Dépendances ROS"
if [[ "${MIRA_DRY_RUN}" != "1" ]]; then
  source /opt/ros/humble/setup.bash
fi
if command -v rosdep >/dev/null 2>&1; then
  if [[ ! -f /etc/ros/rosdep/sources.list.d/20-default.list ]]; then
    run sudo rosdep init
  fi
  run rosdep update
  run rosdep install --from-paths "${MIRA_SOURCE_DIR}/src" --ignore-src -r -y --rosdistro humble
fi

say "Interface web"
if [[ ! -f "${MIRA_SOURCE_DIR}/.env" ]]; then
  run cp "${MIRA_SOURCE_DIR}/.env.example" "${MIRA_SOURCE_DIR}/.env"
fi
run npm --prefix "${MIRA_SOURCE_DIR}/ui-next" ci
run npm --prefix "${MIRA_SOURCE_DIR}/ui-next" run build

say "Construction ROS 2"
if [[ "${MIRA_DRY_RUN}" != "1" ]]; then
  source "${VENV_DIR}/bin/activate"
  cd -- "${MIRA_SOURCE_DIR}"
fi
run colcon build --symlink-install

if [[ "${MIRA_SKIP_MODELS}" != "1" ]]; then
  say "Pocket TTS · voix Estelle"
  run env \
    MIRA_DATA_DIR="${MIRA_INSTALL_ROOT}" \
    MIRA_PYTHON="${VENV_DIR}/bin/python" \
    bash "${MIRA_SOURCE_DIR}/scripts/download-models.sh"
fi

run mkdir -p -- "${HOME}/.local/bin"
run ln -sfn "${MIRA_SOURCE_DIR}/scripts/mira" "${HOME}/.local/bin/mira"

say "Installation terminée"
printf 'Lancez Mira avec : %s\n' "${HOME}/.local/bin/mira start"
printf 'Diagnostic : %s\n' "${HOME}/.local/bin/mira doctor"
