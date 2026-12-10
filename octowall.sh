#!/usr/bin/env bash
set -Eeuo pipefail

APP_NAME="octowall"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_SOURCE="${PROJECT_DIR}/src/${APP_NAME}.py"
SCRIPT_TARGET="${HOME}/.local/bin/${APP_NAME}"
CONFIG_DIR="${HOME}/.config/${APP_NAME}"
CACHE_DIR="${HOME}/.cache/${APP_NAME}"
SYSTEMD_USER_DIR="${HOME}/.config/systemd/user"
SERVICE_FILE="${SYSTEMD_USER_DIR}/${APP_NAME}.service"
CONFIG_FILE="${CONFIG_DIR}/config.json"
CACHE_FILE="${CACHE_DIR}/index.json"
DEFAULT_FOLDER="${HOME}/Pictures/Wallpapers"
DEFAULT_MINUTES="15"
DEFAULT_RECURSIVE="false"

print_error() {
  printf 'Error: %s\n' "$*" >&2
}

fail() {
  print_error "$*"
  exit 1
}

need_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Required command not found: $1"
}

json_escape() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  value="${value//$'\n'/\\n}"
  value="${value//$'\r'/\\r}"
  value="${value//$'\t'/\\t}"
  printf '"%s"' "${value}"
}

usage() {
  cat <<EOF
Usage:
  ./octowall.sh install [options]
  ./octowall.sh uninstall
  ./octowall.sh purge
  ./octowall.sh status
  ./octowall.sh logs
  ./octowall.sh restart
  ./octowall.sh stop
  ./octowall.sh start
  ./octowall.sh once
  ./octowall.sh queue-status
  ./octowall.sh queue-review [limit]
  ./octowall.sh queue-reset
  ./octowall.sh queue-purge
  ./octowall.sh queue-bump <image-path-or-filename>

Install options:
  --folder <path>        Wallpaper folder. Default: ${DEFAULT_FOLDER}
  --minutes <number>    Rotation interval in minutes. Default: ${DEFAULT_MINUTES}
  --recursive           Scan subfolders.
  --no-recursive        Do not scan subfolders.
  --configure           Rewrite config even when it already exists.
  --no-start            Install and enable the service, but do not start/restart it.
  --help                Show this help.

Examples:
  ./octowall.sh install --folder "${DEFAULT_FOLDER}" --minutes 5
  ./octowall.sh status
  ./octowall.sh queue-review 20
  ./octowall.sh queue-bump my-new-wallpaper.jpg
  ./octowall.sh uninstall
  ./octowall.sh purge
EOF
}

write_config() {
  local folder="$1"
  local minutes="$2"
  local recursive="$3"

  mkdir -p "${CONFIG_DIR}"

  cat > "${CONFIG_FILE}" <<JSON
{
  "folder": $(json_escape "${folder}"),
  "minutes": ${minutes},
  "recursive": ${recursive}
}
JSON
}

write_service() {
  mkdir -p "${SYSTEMD_USER_DIR}"

  cat > "${SERVICE_FILE}" <<SERVICE
[Unit]
Description=octowall GNOME wallpaper rotator
Documentation=https://github.com/llewellyn/octowall
After=graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=%h/.local/bin/octowall daemon
Restart=on-failure
RestartSec=10

[Install]
WantedBy=graphical-session.target
SERVICE
}

validate_minutes() {
  local minutes="$1"

  [[ "${minutes}" =~ ^[0-9]+$ ]] || fail "Minutes must be a positive integer."
  (( minutes >= 1 )) || fail "Minutes must be 1 or greater."
}

normalise_bool() {
  local value="${1,,}"

  case "${value}" in
    true|yes|y|1) printf 'true' ;;
    false|no|n|0) printf 'false' ;;
    *) fail "Boolean value must be true or false, not: $1" ;;
  esac
}

install_app() {
  local folder="${DEFAULT_FOLDER}"
  local minutes="${DEFAULT_MINUTES}"
  local recursive="${DEFAULT_RECURSIVE}"
  local configure="false"
  local start_service="true"

  while [[ $# -gt 0 ]]; do
    case "$1" in
      --folder)
        [[ $# -ge 2 ]] || fail "--folder requires a path."
        folder="$2"
        configure="true"
        shift 2
        ;;
      --minutes)
        [[ $# -ge 2 ]] || fail "--minutes requires a number."
        minutes="$2"
        configure="true"
        shift 2
        ;;
      --recursive)
        recursive="true"
        configure="true"
        shift
        ;;
      --no-recursive)
        recursive="false"
        configure="true"
        shift
        ;;
      --configure)
        configure="true"
        shift
        ;;
      --no-start)
        start_service="false"
        shift
        ;;
      --help|-h)
        usage
        exit 0
        ;;
      *)
        fail "Unknown install option: $1"
        ;;
    esac
  done

  need_command python3
  need_command gsettings
  need_command systemctl

  [[ -f "${SCRIPT_SOURCE}" ]] || fail "Could not find ${SCRIPT_SOURCE}. Run this script from the project root."

  python3 -m py_compile "${SCRIPT_SOURCE}" || fail "Python syntax check failed for ${SCRIPT_SOURCE}."
  validate_minutes "${minutes}"
  recursive="$(normalise_bool "${recursive}")"

  mkdir -p "${HOME}/.local/bin" "${CACHE_DIR}" "${folder}"
  install -m 0755 "${SCRIPT_SOURCE}" "${SCRIPT_TARGET}"
  write_service

  if [[ ! -f "${CONFIG_FILE}" || "${configure}" == "true" ]]; then
    write_config "${folder}" "${minutes}" "${recursive}"
  fi

  systemctl --user daemon-reload
  systemctl --user enable "${APP_NAME}.service" >/dev/null

  if [[ "${start_service}" == "true" ]]; then
    systemctl --user restart "${APP_NAME}.service"
  fi

  cat <<EOF
Installed ${APP_NAME}.

Runtime script: ${SCRIPT_TARGET}
Config file:    ${CONFIG_FILE}
Cache file:     ${CACHE_FILE}
Service file:   ${SERVICE_FILE}

Commands:
  ./octowall.sh status
  ./octowall.sh logs
  ./octowall.sh queue-status
  ./octowall.sh queue-review 20
EOF
}

uninstall_app() {
  need_command systemctl

  systemctl --user disable --now "${APP_NAME}.service" >/dev/null 2>&1 || true
  rm -f "${SERVICE_FILE}"
  rm -f "${SCRIPT_TARGET}"
  systemctl --user daemon-reload >/dev/null 2>&1 || true

  cat <<EOF
Uninstalled ${APP_NAME}.

Removed:
  ${SCRIPT_TARGET}
  ${SERVICE_FILE}

Kept:
  ${CONFIG_DIR}
  ${CACHE_DIR}

Run './octowall.sh purge' to remove config and queue/cache files too.
EOF
}

purge_app() {
  uninstall_app
  rm -rf "${CONFIG_DIR}" "${CACHE_DIR}"

  cat <<EOF
Purged ${APP_NAME}.

Removed:
  ${CONFIG_DIR}
  ${CACHE_DIR}
EOF
}

status_app() {
  need_command systemctl

  systemctl --user status "${APP_NAME}.service" --no-pager || true

  if [[ -x "${SCRIPT_TARGET}" ]]; then
    printf '\nQueue status:\n'
    "${SCRIPT_TARGET}" queue status || true
  fi
}

logs_app() {
  need_command journalctl
  journalctl --user -u "${APP_NAME}.service" -f
}

run_installed() {
  [[ -x "${SCRIPT_TARGET}" ]] || fail "${APP_NAME} is not installed at ${SCRIPT_TARGET}. Run './octowall.sh install' first."
  "${SCRIPT_TARGET}" "$@"
}

main() {
  local command="${1:-help}"
  shift || true

  case "${command}" in
    install)
      install_app "$@"
      ;;
    uninstall)
      uninstall_app
      ;;
    purge)
      purge_app
      ;;
    status)
      status_app
      ;;
    logs)
      logs_app
      ;;
    restart)
      need_command systemctl
      systemctl --user restart "${APP_NAME}.service"
      ;;
    stop)
      need_command systemctl
      systemctl --user stop "${APP_NAME}.service"
      ;;
    start)
      need_command systemctl
      systemctl --user start "${APP_NAME}.service"
      ;;
    once)
      run_installed once
      ;;
    queue-status)
      run_installed queue status
      ;;
    queue-review)
      if [[ $# -gt 0 ]]; then
        run_installed queue review --limit "$1"
      else
        run_installed queue review
      fi
      ;;
    queue-reset)
      run_installed queue reset
      ;;
    queue-purge)
      run_installed queue purge
      ;;
    queue-bump)
      [[ $# -ge 1 ]] || fail "queue-bump requires an image path or filename."
      run_installed queue bump "$1"
      ;;
    help|--help|-h)
      usage
      ;;
    *)
      usage
      fail "Unknown command: ${command}"
      ;;
  esac
}

main "$@"
