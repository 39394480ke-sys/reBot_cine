#!/bin/bash
# Run one command on one arm's main controller board, inside ~/reBot_cine with the cine environment.
# First argument: the arm, a or b (default a).
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-}" in a|b) ARM=$1; shift ;; esac
source scripts/pi.env
TTY=""; [ -t 0 ] && TTY="-t"
ssh $TTY "$PI_HOST" "cd $PI_DIR && PATH=$PI_ENV/bin:\$PATH $*"
