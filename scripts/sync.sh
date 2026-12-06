#!/bin/bash
# One-way copy of the code to the Raspberry Pi. Never touches data/ on the Pi.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/pi.env
rsync -az --delete --safe-links --rsync-path="$PI_RSYNC" \
  --exclude /data/ --exclude .git/ --exclude node_modules/ --exclude __pycache__/ \
  --exclude '*.egg-info/' --exclude build/ --exclude .DS_Store \
  --exclude /.code_rev \
  ./ "$PI_HOST:$PI_DIR/"
REV=$(bash scripts/code_rev.sh)
printf -v REV_PATH '%q' "$PI_DIR/.code_rev"
printf '%s\n' "$REV" | ssh "$PI_HOST" "cat > $REV_PATH"
echo "synced to $PI_HOST:$PI_DIR"
