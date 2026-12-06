#!/usr/bin/env bash
# Authenticate the turntable SSH transport once; never store a password.
set -euo pipefail
cd "$(dirname "$0")/.."
TURNTABLE_SOCKET="${XDG_RUNTIME_DIR:-/tmp}/rebot-turntable-$(id -u).sock"
if ! ssh -S "$TURNTABLE_SOCKET" -O check root@192.168.25.201 2>/dev/null; then
  ssh -M -S "$TURNTABLE_SOCKET" -o ControlPersist=8h \
    -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
    -o StrictHostKeyChecking=accept-new -fN root@192.168.25.201
fi
python3 - "$TURNTABLE_SOCKET" <<'PY'
import json, pathlib, sys
path = pathlib.Path('data/computer/turntable.json')
path.parent.mkdir(parents=True, exist_ok=True)
config = json.loads(path.read_text()) if path.exists() else {}
config['ssh_control_path'] = sys.argv[1]
path.write_text(json.dumps(config, indent=2)+'\n')
PY
echo '转盘 SSH 已连接；在工作台点击「重新连接转盘」或刷新页面。'
