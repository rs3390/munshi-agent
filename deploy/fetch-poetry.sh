#!/bin/sh
# Bring the agent its diwan: download the Rekhta ghazal collection and build
# the couplet file he quotes from. Run once on the Pi; safe to run again.
#   deploy/fetch-poetry.sh
# The texts stay on this Pi, outside both repositories. Credit: Rekhta
# Foundation (rekhta.org), collected at github.com/amir9ume/urdu_ghazals_rekhta.
# Only classical poets are kept; see POETS in munshi/poetry.py.

set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="$HOME/.local/share/munshi"
SRC="$HOME_DIR/poetry-src"
mkdir -p "$HOME_DIR"

if [ -d "$SRC/.git" ]; then
    git -C "$SRC" pull -q --ff-only
else
    git clone -q --depth 1 https://github.com/amir9ume/urdu_ghazals_rekhta.git "$SRC"
fi

rm -rf "$HOME_DIR/poetry-extracted"
python3 -m zipfile -e "$SRC/dataset/dataset.zip" "$HOME_DIR/poetry-extracted"

cd "$REPO"
python3 -m munshi poetry-build "$HOME_DIR/poetry-extracted/dataset"
python3 -m munshi --once "sher dil-e-naadaan"
