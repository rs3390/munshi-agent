#!/bin/sh
# Give the agent its Signal number. Run once on the Pi, from the repository,
# in a terminal where you can paste and type:
#   deploy/register-signal.sh
# It registers the agent's number with signal-cli, names it, optionally sets
# a registration lock PIN, writes [signal] into config.ini, starts the
# Signal service, and sends you a first message. Safe to run again: a number
# already registered is not registered twice.

set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

command -v signal-cli >/dev/null || { echo "signal-cli is missing. Run deploy/update-signal-cli.sh first."; exit 1; }
signal-cli --version >/dev/null 2>&1 || { echo "signal-cli will not start. Run deploy/update-signal-cli.sh again and read its output."; exit 1; }

is_number() { echo "$1" | grep -Eq '^\+[1-9][0-9]{7,14}$'; }

printf "The agent's number (the Google Voice one), as +1XXXXXXXXXX: "
read -r ACCOUNT
is_number "$ACCOUNT" || { echo "That is not a number in the form +1XXXXXXXXXX."; exit 1; }

printf "Your own Signal number, the only one he will answer: "
read -r FOUNDER
is_number "$FOUNDER" || { echo "That is not a number in the form +1XXXXXXXXXX."; exit 1; }
[ "$ACCOUNT" != "$FOUNDER" ] || { echo "The two numbers must differ."; exit 1; }

# The service holds the account while it runs; signal-cli needs it free here.
# Stop it only now that the input is good, and start it again if anything
# below fails, so a mistake never leaves a working bridge switched off.
WAS_RUNNING=no
if systemctl is-active --quiet munshi-signal 2>/dev/null; then
    WAS_RUNNING=yes
    sudo systemctl stop munshi-signal
fi
restore() {
    status=$?
    if [ "$status" -ne 0 ] && [ "$WAS_RUNNING" = yes ]; then
        echo "Something failed; starting the Signal service again as it was."
        sudo systemctl start munshi-signal || true
    fi
}
trap restore EXIT

if signal-cli listAccounts 2>/dev/null | grep -qF "$ACCOUNT"; then
    echo "$ACCOUNT is already registered on this Pi. Skipping registration."
else
    echo
    echo "Signal wants proof you are a person. On your Mac:"
    echo "  1. Open https://signalcaptchas.org/registration/generate.html"
    echo "  2. Solve the puzzle."
    echo "  3. Right-click 'Open Signal' and copy the link (it starts signalcaptcha://)."
    printf "Paste the link here: "
    read -r CAPTCHA
    case "$CAPTCHA" in
        signalcaptcha://*) ;;
        *) echo "That link should start with signalcaptcha://"; exit 1 ;;
    esac

    printf "Code by text or by voice call? Text often fails on Google Voice. [text/voice]: "
    read -r HOW
    if [ "$HOW" = "voice" ]; then
        # Signal insists on a text attempt before it will call.
        signal-cli -a "$ACCOUNT" register --captcha "$CAPTCHA" || true
        echo "Waiting 65 seconds; Signal calls only after a text attempt has had a minute."
        sleep 65
        signal-cli -a "$ACCOUNT" register --voice --captcha "$CAPTCHA" || {
            echo "The call request failed. The captcha may have expired: run this again with a fresh one."; exit 1; }
        echo "Google Voice will ring. Let it go to voicemail; the transcript holds the code."
    else
        signal-cli -a "$ACCOUNT" register --captcha "$CAPTCHA" || {
            echo "Registration failed. The captcha lasts about a minute: run this again with a fresh one."; exit 1; }
        echo "A text with a six-digit code is on its way to Google Voice."
    fi

    printf "The code: "
    read -r CODE
    signal-cli -a "$ACCOUNT" verify "$CODE" || { echo "Verification failed. Run this again."; exit 1; }
    echo "Registered."
fi

# The profile name is the agent's name from config.ini ([agent] name), or Bob.
NAME="$(sed -n 's/^name *= *\(.*[^ ]\) *$/\1/p' config.ini 2>/dev/null | head -1)"
NAME="${NAME:-Bob}"
signal-cli -a "$ACCOUNT" updateProfile --given-name "$NAME" --about "personal agent" >/dev/null && echo "Named $NAME."

printf "Set a registration lock PIN so nobody can take the number? Recommended. [y/n]: "
read -r LOCK
if [ "$LOCK" = "y" ]; then
    stty -echo; printf "PIN (4 or more digits; keep it in your password manager): "; read -r PIN; stty echo; echo
    signal-cli -a "$ACCOUNT" setPin "$PIN" && echo "Registration lock on."
    unset PIN
fi

[ -f config.ini ] || cp config.example.ini config.ini
python3 - "$ACCOUNT" "$FOUNDER" <<'PY'
import re, sys
account, founder = sys.argv[1], sys.argv[2]
path = "config.ini"
lines = open(path).read().splitlines()
start = next((i for i, l in enumerate(lines) if l.strip() == "[signal]"), None)
if start is None:
    lines += ["", "[signal]"]
    start = len(lines) - 1
end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("[")), len(lines))
found = set()
for i in range(start + 1, end):
    for key, value in (("account", account), ("founder", founder)):
        if re.match(r"^#?\s*%s\s*=" % key, lines[i]):
            if key in found:
                continue
            lines[i] = "%s = %s" % (key, value)
            found.add(key)
for key, value in (("account", account), ("founder", founder)):
    if key not in found:
        lines.insert(start + 1, "%s = %s" % (key, value))
open(path, "w").write("\n".join(lines) + "\n")
print("config.ini: [signal] account and founder set.")
PY

# Send before the service starts: only one signal-cli may hold the account.
if signal-cli -a "$ACCOUNT" send -m "$NAME here. Reply 'status' to check I can hear you." "$FOUNDER" >/dev/null; then
    echo "A first message is on its way to your phone. It arrives as a message request: accept it."
else
    echo "The first message did not send. Is $FOUNDER registered on Signal?"
fi

deploy/install.sh

echo
echo "Note: signal-cli and the service share the account. Use 'sudo systemctl stop munshi-signal'"
echo "before running signal-cli by hand."
