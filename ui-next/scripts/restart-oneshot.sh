#!/usr/bin/env bash

set -Eeuo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
WORKSPACE_DIR="$(cd -- "${APP_DIR}/.." && pwd)"
RUNTIME_DIR="${APP_DIR}/.runtime"
UI_PID_FILE="${RUNTIME_DIR}/ui-next.pid"
ROS_PID_FILE="${RUNTIME_DIR}/ros-nodes.pids"
UI_LOG_FILE="${RUNTIME_DIR}/ui-next.log"
LOCK_FILE="${RUNTIME_DIR}/restart.lock"

ROS_SETUP="${ROS_SETUP:-/opt/ros/humble/setup.bash}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-3000}"
WS_HOST="${WS_HOST:-127.0.0.1}"
WS_PORT="${WS_PORT:-8765}"
STOP_TIMEOUT="${STOP_TIMEOUT:-10}"
START_TIMEOUT="${START_TIMEOUT:-30}"
NODE_START_TIMEOUT="${NODE_START_TIMEOUT:-90}"

ROS_NODES=(
  ui_bridge_node
  memory_node
  cognition_node
  orchestrator_node
  expression_controller_node
  attention_node
  audio_node
  stt_node
  diarization_node
  tts_node
  vision_node
)

mkdir -p -- "${RUNTIME_DIR}"

if [[ ! -f "${ROS_SETUP}" ]]; then
  echo "Environnement ROS introuvable : ${ROS_SETUP}" >&2
  exit 1
fi
if [[ ! -f "${WORKSPACE_DIR}/install/setup.bash" ]]; then
  echo "Workspace ROS non construit : ${WORKSPACE_DIR}/install/setup.bash est absent." >&2
  exit 1
fi

# Les scripts setup ne sont pas compatibles avec `set -u` dans toutes les versions.
set +u
source "${ROS_SETUP}"
source "${WORKSPACE_DIR}/install/setup.bash"
set -u

for dependency in npm ros2 setsid curl python3 timeout; do
  if ! command -v "${dependency}" >/dev/null 2>&1; then
    echo "Commande requise introuvable : ${dependency}" >&2
    exit 1
  fi
done

for setting in PORT WS_PORT STOP_TIMEOUT START_TIMEOUT NODE_START_TIMEOUT; do
  if [[ ! "${!setting}" =~ ^[1-9][0-9]*$ ]]; then
    echo "${setting} doit être un entier strictement positif." >&2
    exit 1
  fi
done

if (( PORT > 65535 || WS_PORT > 65535 )); then
  echo "PORT et WS_PORT doivent être compris entre 1 et 65535." >&2
  exit 1
fi

if command -v flock >/dev/null 2>&1; then
  exec 9>"${LOCK_FILE}"
  if ! flock -n 9; then
    echo "Un redémarrage est déjà en cours." >&2
    exit 1
  fi
fi

is_running() {
  local pid="$1"
  kill -0 "${pid}" 2>/dev/null
}

belongs_to_directory() {
  local pid="$1"
  local directory="$2"
  [[ "$(readlink -f "/proc/${pid}/cwd" 2>/dev/null || true)" == "${directory}" ]]
}

terminate_instance() {
  local pid="$1"
  local pgid deadline

  pgid="$(ps -o pgid= -p "${pid}" | tr -d '[:space:]')"
  if [[ "${pgid}" == "${pid}" ]]; then
    kill -TERM -- "-${pid}" 2>/dev/null || true
  else
    kill -TERM "${pid}" 2>/dev/null || true
  fi

  deadline=$((SECONDS + STOP_TIMEOUT))
  while is_running "${pid}" && (( SECONDS < deadline )); do
    sleep 0.2
  done

  if is_running "${pid}"; then
    echo "Arrêt forcé du PID ${pid} après ${STOP_TIMEOUT}s." >&2
    if [[ "${pgid}" == "${pid}" ]]; then
      kill -KILL -- "-${pid}" 2>/dev/null || true
    else
      kill -KILL "${pid}" 2>/dev/null || true
    fi
  fi
}

stop_ui() {
  local pid

  [[ -f "${UI_PID_FILE}" ]] || return 0
  pid="$(<"${UI_PID_FILE}")"

  if [[ "${pid}" =~ ^[0-9]+$ ]] && is_running "${pid}"; then
    if belongs_to_directory "${pid}" "${APP_DIR}"; then
      echo "Arrêt de l'interface (PID ${pid})…"
      terminate_instance "${pid}"
    else
      echo "Le PID UI ${pid} appartient à un autre processus ; aucun arrêt effectué." >&2
    fi
  fi
  rm -f -- "${UI_PID_FILE}"
}

stop_ros_nodes() {
  local node pid

  [[ -f "${ROS_PID_FILE}" ]] || return 0
  while read -r node pid; do
    [[ "${pid:-}" =~ ^[0-9]+$ ]] || continue
    if is_running "${pid}" && belongs_to_directory "${pid}" "${WORKSPACE_DIR}"; then
      echo "Arrêt ROS : ${node} (PID ${pid})…"
      terminate_instance "${pid}"
    fi
  done <"${ROS_PID_FILE}"
  rm -f -- "${ROS_PID_FILE}"
}

websocket_is_open() {
  local host="$1"
  local port="$2"
  python3 -c \
    'import sys; from websockets.sync.client import connect; ws=connect(f"ws://{sys.argv[1]}:{sys.argv[2]}", open_timeout=1); ws.close()' \
    "${host}" "${port}" >/dev/null 2>&1
}

start_ros_nodes() {
  local node pid log_file deadline health_host

  : >"${ROS_PID_FILE}"
  cd -- "${WORKSPACE_DIR}"
  echo "Démarrage de ${#ROS_NODES[@]} nœuds ROS 2…"

  for node in "${ROS_NODES[@]}"; do
    log_file="${RUNTIME_DIR}/ros-${node}.log"
    printf '\n[%s] Redémarrage one-shot\n' "$(date --iso-8601=seconds)" >>"${log_file}"
    if [[ "${node}" == "ui_bridge_node" ]]; then
      nohup setsid ros2 run robot_perception "${node}" --ros-args \
        -p "ws_host:=${WS_HOST}" -p "ws_port:=${WS_PORT}" \
        -p "ws_token:=${MIRA_WS_TOKEN:-}" \
        9>&- </dev/null >>"${log_file}" 2>&1 &
    else
      nohup setsid ros2 run robot_perception "${node}" \
        9>&- </dev/null >>"${log_file}" 2>&1 &
    fi
    pid=$!
    printf '%s %s\n' "${node}" "${pid}" >>"${ROS_PID_FILE}"
  done

  health_host="${WS_HOST}"
  if [[ "${health_host}" == "0.0.0.0" || "${health_host}" == "::" ]]; then
    health_host="127.0.0.1"
  fi

  deadline=$((SECONDS + START_TIMEOUT))
  while (( SECONDS < deadline )); do
    if websocket_is_open "${health_host}" "${WS_PORT}"; then
      echo "Bridge WebSocket prêt sur ${health_host}:${WS_PORT}."
      return
    fi
    sleep 0.5
  done

  echo "Le bridge WebSocket ne répond pas sur ${health_host}:${WS_PORT}." >&2
  tail -n 30 -- "${RUNTIME_DIR}/ros-ui_bridge_node.log" >&2 || true
  return 1
}

start_ui() {
  local pid deadline health_host npm_command

  if [[ ! -d "${APP_DIR}/node_modules" ]]; then
    echo "Dépendances absentes : exécutez 'npm install' dans ${APP_DIR}." >&2
    return 1
  fi

  npm_command="start"
  if [[ ! -f "${APP_DIR}/.next/BUILD_ID" ]]; then
    npm_command="dev"
    echo "Build de production absent ; démarrage de l'interface en mode développement." >&2
  fi

  echo "Démarrage de l'interface sur ${HOST}:${PORT}…"
  printf '\n[%s] Redémarrage one-shot\n' "$(date --iso-8601=seconds)" >>"${UI_LOG_FILE}"

  cd -- "${APP_DIR}"
  NEXT_PUBLIC_ROBOT_WS_PORT="${WS_PORT}" \
    nohup setsid npm run "${npm_command}" -- --hostname "${HOST}" --port "${PORT}" \
    9>&- </dev/null >>"${UI_LOG_FILE}" 2>&1 &
  pid=$!
  printf '%s\n' "${pid}" >"${UI_PID_FILE}"

  health_host="${HOST}"
  if [[ "${health_host}" == "0.0.0.0" || "${health_host}" == "::" ]]; then
    health_host="127.0.0.1"
  fi

  deadline=$((SECONDS + START_TIMEOUT))
  while (( SECONDS < deadline )); do
    if ! is_running "${pid}"; then
      break
    fi
    if curl --silent --fail --max-time 1 "http://${health_host}:${PORT}/" >/dev/null; then
      echo "Interface prête sur http://${health_host}:${PORT}/ (PID ${pid})."
      return
    fi
    sleep 0.5
  done

  echo "Échec du démarrage de l'interface. Dernières lignes du journal :" >&2
  tail -n 30 -- "${UI_LOG_FILE}" >&2 || true
  if is_running "${pid}" && belongs_to_directory "${pid}" "${APP_DIR}"; then
    terminate_instance "${pid}"
  fi
  rm -f -- "${UI_PID_FILE}"
  return 1
}

verify_ros_nodes() {
  local deadline graph node pid
  local -a missing failed

  deadline=$((SECONDS + NODE_START_TIMEOUT))
  while (( SECONDS < deadline )); do
    graph="$(timeout 5 ros2 node list --no-daemon --spin-time 1 2>/dev/null || true)"
    missing=()
    for node in "${ROS_NODES[@]}"; do
      if ! grep -Fxq "/${node}" <<<"${graph}"; then
        missing+=("${node}")
      fi
    done
    ((${#missing[@]} == 0)) && break
    sleep 1
  done

  failed=()
  while read -r node pid; do
    if ! is_running "${pid}"; then
      failed+=("${node}")
    fi
  done <"${ROS_PID_FILE}"

  if ((${#missing[@]} == 0)); then
    echo "Pile ROS 2 opérationnelle : ${#ROS_NODES[@]}/${#ROS_NODES[@]} nœuds connectés."
    return
  fi

  echo "Pile ROS 2 incomplète. Nœuds non découverts : ${missing[*]}." >&2
  if ((${#failed[@]} > 0)); then
    echo "Processus arrêtés prématurément : ${failed[*]}." >&2
    for node in "${failed[@]}"; do
      echo "--- ros-${node}.log" >&2
      tail -n 15 -- "${RUNTIME_DIR}/ros-${node}.log" >&2 || true
    done
  fi
  return 1
}

stop_ui
stop_ros_nodes

if ! start_ros_nodes; then
  echo "La pile ROS n'a pas pu démarrer ; nettoyage des processus lancés." >&2
  stop_ros_nodes
  exit 1
fi

if ! verify_ros_nodes; then
  echo "La pile ROS est incomplète ; l'interface ne sera pas lancée." >&2
  stop_ros_nodes
  exit 1
fi

if ! start_ui; then
  echo "L'interface n'a pas pu démarrer ; nettoyage de la pile ROS." >&2
  stop_ros_nodes
  exit 1
fi

echo "Redémarrage terminé. Journaux : ${RUNTIME_DIR}"
