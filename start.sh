#!/bin/sh
# Start (or resume) the full tagging run in the background and keep the Mac awake while it runs.
REPO="$(cd "$(dirname "$0")" && pwd)"
DATA="${PHOTO_TAGGER_DATA:-$HOME/photo-tagging}"
MODEL="${PHOTO_TAGGER_MODEL:-gemma4:12b}"
mkdir -p "$DATA"
[ -f "$DATA/all.txt" ] || "$REPO/.venv/bin/python" "$REPO/tagger.py" list
nohup caffeinate -ims "$REPO/.venv/bin/python" "$REPO/tagger.py" full "$MODEL" >> "$DATA/run.log" 2>&1 < /dev/null &
echo "Started. Progress: $DATA/progress.html"
