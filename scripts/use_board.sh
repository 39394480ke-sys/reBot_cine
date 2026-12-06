#!/bin/bash
# Pick the main controller board and, optionally, its IP:
#   scripts/use_board.sh                 show the current board and address
#   scripts/use_board.sh rdk | pi | p7 | turn   switch board (keeps that board's saved IP)
#   scripts/use_board.sh rdk 192.168.1.50   switch and set its IP (saved in data/computer/ip_rdk)
#   scripts/use_board.sh rdk default     switch and go back to the default IP in scripts/pi.env
# Writes data/computer/board for the scripts and points data/computer/settings.json (the web page) at it.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ $# -eq 0 ]; then source scripts/pi.env; echo "$BOARD  $PI_HOST:$PI_PORT"; exit; fi
case "$1" in rdk|pi|p7|turn) ;; *) echo "usage: $0 [rdk|pi|p7|turn] [IP|default]" >&2; exit 1 ;; esac
if [ $# -ge 2 ]; then
  if [ "$2" = default ]; then
    rm -f "data/computer/ip_$1"
  elif [[ "$2" =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
    mkdir -p data/computer
    echo "$2" > "data/computer/ip_$1"
  else
    echo "不是有效的 IP 或主机名：$2" >&2; exit 1
  fi
fi
mkdir -p data/computer
echo "$1" > data/computer/board
source scripts/pi.env
printf '{\n  "pi_host": "%s",\n  "pi_port": %s,\n  "board": "%s"\n}\n' "$PI_IP" "$PI_PORT" "$BOARD" > data/computer/settings.json
echo "$BOARD  $PI_HOST:$PI_PORT  (restart the reBot_cine App or the local service to use it)"
