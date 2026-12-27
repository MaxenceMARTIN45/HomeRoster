#!/usr/bin/env bash
# Run a HomeRoster command in the container, as the service user and with the running service's settings:
#    bash /opt/homeroster/scripts/proxmox/cli.sh apply-language jellyfin
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
PID=$(systemctl show -p MainPID --value homeroster)
[ "${PID:-0}" != 0 ] || { echo "HomeRoster is not running: systemctl start homeroster" >&2; exit 1; }
# Exported rather than passed as arguments: the secrets must not show up in `ps`.
while IFS= read -r -d '' setting; do export "${setting?}"; done < "/proc/$PID/environ"
cd /opt/homeroster
exec runuser -u homeroster -- .venv/bin/python -m homeroster "$@"
