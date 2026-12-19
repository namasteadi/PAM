#!/usr/bin/env bash
# Kept for older instructions: the service is now managed by `pam service`.
#   scripts/install_launchd.sh            install or reinstall
#   scripts/install_launchd.sh uninstall  stop and remove
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${1:-}" == "uninstall" ]]; then exec uv run pam service uninstall; fi
exec uv run pam service install
