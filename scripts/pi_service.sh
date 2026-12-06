#!/bin/bash
# Safe remote service management. --force only bypasses an unavailable status API.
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
LOG="data/pi/logs/service.log"
ACTION=${1:-}
shift || true
DRIVER=sim
FORCE=0
for arg in "$@"; do
  case "$arg" in
    sim|real) DRIVER=$arg ;;
    --force) FORCE=1 ;;
    *) echo "未知参数：$arg" >&2; exit 1 ;;
  esac
done
case "$ACTION" in
  status) ssh "$PI_HOST" "pgrep -af '^python -m pi[.]service' || echo 'not running'"; exit ;;
  log) ssh -t "$PI_HOST" "tail -n 50 -f $PI_DIR/$LOG"; exit ;;
  start|stop) ;;
  *) echo "usage: $0 [a|b|all] start [sim|real] [--force] | stop [--force] | status | log"; exit 1 ;;
esac
printf -v remote 'bash -s -- %q %q %q %q %q %q %q' "$ACTION" "$DRIVER" "$FORCE" "$PI_DIR" "$PI_ENV" "$PI_PORT" "$PI_ARM"
ssh -o BatchMode=yes -o ConnectTimeout=3 "$PI_HOST" "$remote" <<'REMOTE'
set -euo pipefail
action=$1 driver=$2 force=$3 project=$4 env_dir=$5 port=$6 arm=${7:-}
project=${project/#\~/$HOME}
env_dir=${env_dir/#\~/$HOME}
cd "$project"
if pgrep -f '^python -m pi[.]service' >/dev/null; then
  status=$(curl --silent --show-error --fail --max-time 2 "http://127.0.0.1:$port/api/status" 2>/dev/null || true)
  decision=$("$env_dir/bin/python" -c '
import json, pathlib, sys
try:
    s = json.loads(sys.argv[1])
    assert isinstance(s["state"], str) and type(s["is_sim"]) is bool
    assert "code_rev" in s
except (ValueError, KeyError, TypeError, AssertionError):
    print("unavailable")
else:
    p = pathlib.Path(".code_rev")
    rev = p.read_text().strip() if p.exists() else None
    if sys.argv[2] == "start" and s["is_sim"] == (sys.argv[3] == "sim") and s["code_rev"] == rev:
        print("running")
    elif s["state"] in ("DISABLED", "DISCONNECTED"):
        print("safe")
    else:
        print("unsafe:" + s["state"])
' "$status" "$action" "$driver")
  case "$decision" in
    running) echo "已在运行"; exit 0 ;;
    safe) ;;
    unavailable)
      if [ "$force" != 1 ]; then
        echo "拒绝启停：服务在运行，但状态接口无回应。确认机械臂已失能或断电后，才可手动加 --force。" >&2
        exit 1
      fi ;;
    *) echo "拒绝启停：当前状态 ${decision#unsafe:}，请先在网页上确认故障、失能。" >&2; exit 1 ;;
  esac
  pkill -f '^python -m pi[.]service'
  # Never launch a second executor while the old process is shutting down.
  for ((i=0; i<50; i++)); do
    if ! pgrep -f '^python -m pi[.]service' >/dev/null; then break; fi
    sleep 0.1
  done
  if pgrep -f '^python -m pi[.]service' >/dev/null; then
    echo "服务尚未退出，拒绝启动第二个服务。" >&2; exit 1
  fi
elif [ "$action" = stop ]; then
  echo 'not running'; exit 0
fi
if [ "$action" = stop ]; then echo stopped; exit 0; fi
mkdir -p data/pi/logs
arm_args=(); [ -n "$arm" ] && arm_args=(--arm "$arm")  # this board only runs one arm
PATH="$env_dir/bin:$PATH" nohup python -m pi.service --driver "$driver" "${arm_args[@]}" --port "$port" \
  > data/pi/logs/service.log 2>&1 < /dev/null &
pid=$!
# Wait for the status API (about 6 s on the RDK X5, 4 s on the Pi), at most 30 s.
for ((i=0; i<60; i++)); do
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  if curl --silent --fail --max-time 1 "http://127.0.0.1:$port/api/status" >/dev/null; then break; fi
  sleep 0.5
done
tail -5 data/pi/logs/service.log
if ! kill -0 "$pid" 2>/dev/null; then echo "主控板服务启动失败，请查看日志。" >&2; exit 1; fi
REMOTE
