#!/bin/bash
# One-way copy of the code to an arm's main controller board (a, b or all). Never touches data/ there.
set -euo pipefail
cd "$(dirname "$0")/.."
# First argument: the arm, a or b; all (or none) runs this once per arm in data/computer/arms.json.
case "${1:-}" in
  a|b) ARM=$1; shift ;;
  *) [ "${1:-}" = all ] && shift
     status=0
     for arm in $(python3 computer/arms.py ids); do
       echo "== $arm 臂"; bash "$0" "$arm" ${@+"$@"} || status=1
     done
     exit $status ;;
esac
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
