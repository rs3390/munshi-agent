#!/bin/sh
# Install or update the agent as a service on the Pi. Run from the repository:
#   deploy/install.sh
# Safe to run again after a git pull.

set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(id -un)"
UNIT=/etc/systemd/system/munshi.service

cd "$REPO"

if [ ! -f config.ini ]; then
    cp config.example.ini config.ini
    # Listen on this machine's Tailscale address, so the Mac can reach it.
    sed -i 's/^bind = 127.0.0.1$/bind = tailscale/' config.ini
    echo "created config.ini (listening on the Tailscale address)"
fi

python3 -m munshi token

sed -e "s|__USER__|$USER_NAME|" -e "s|__REPO__|$REPO|" deploy/munshi.service | sudo tee "$UNIT" >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable munshi.service >/dev/null 2>&1
sudo systemctl restart munshi.service
sleep 3
sudo systemctl --no-pager --lines=8 status munshi.service || true

echo
echo "Logs:    journalctl -u munshi -f"
echo "Stop:    sudo systemctl stop munshi"
echo "Start:   sudo systemctl start munshi"

# The Signal bridge, only once the agent's number is set in config.ini.
SIGNAL_UNIT=/etc/systemd/system/munshi-signal.service
if grep -Eq '^account *= *\+[0-9]+' config.ini; then
    sed -e "s|__USER__|$USER_NAME|" -e "s|__REPO__|$REPO|" deploy/munshi-signal.service | sudo tee "$SIGNAL_UNIT" >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable munshi-signal.service >/dev/null 2>&1
    sudo systemctl restart munshi-signal.service
    echo
    echo "Signal:  journalctl -u munshi-signal -f   (off: sudo systemctl stop munshi-signal)"
else
    echo
    echo "Signal:  not set up (add [signal] account and founder to config.ini, then run this again)"
fi
