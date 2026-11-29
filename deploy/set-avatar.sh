#!/bin/sh
# Give the agent a face on Signal. Run on the machine it runs on, from the repository:
#   deploy/set-avatar.sh path/to/image.png
# The repository ships no picture. Bring your own.

set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"
IMAGE="${1:-}"
[ -n "$IMAGE" ] || { echo "usage: deploy/set-avatar.sh path/to/image.png"; exit 1; }
[ -f "$IMAGE" ] || { echo "no image at $IMAGE"; exit 1; }
ACCOUNT="$(sed -n 's/^account *= *\(+[0-9]*\).*/\1/p' config.ini 2>/dev/null | head -1)"
[ -n "$ACCOUNT" ] || { echo "no [signal] account in config.ini; run deploy/register-signal.sh first"; exit 1; }

# The service holds the account while it runs; signal-cli needs it free.
sudo systemctl stop munshi-signal 2>/dev/null || true
signal-cli -a "$ACCOUNT" updateProfile --avatar "$IMAGE" && echo "Avatar set."
sudo systemctl start munshi-signal 2>/dev/null || true
