#!/bin/bash
# Create or update the cine environment on the Raspberry Pi and install the pi package group.
# Downloads go through the Mac's proxy (SSH reverse tunnel), because the Pi has none.
# Run scripts/sync.sh first so the Pi has the current environment.yml and pyproject.toml.
#
# The P7 board (scripts/pi.env PI_EXTRA = pi,p7) has a small disk and no C++ compiler: ruckig has
# no aarch64 wheel, so a throwaway conda compiler env builds it and is removed afterwards, and the
# package caches are cleared at the end.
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
GROUP="${1:-$PI_EXTRA}"   # pass "base" to install without the pi group
EXTRA="[$GROUP]"; [ "$GROUP" = base ] && EXTRA=''
LEAN=0; [ "$BOARD" = p7 ] && LEAN=1
# If the port is already forwarded (e.g. an open "ssh -R" window), that tunnel is used instead.
ssh -o ExitOnForwardFailure=no -R "$MAC_PROXY_PORT:127.0.0.1:$MAC_PROXY_PORT" "$PI_HOST" bash -s <<REMOTE
set -euo pipefail
export https_proxy=http://127.0.0.1:$MAC_PROXY_PORT http_proxy=http://127.0.0.1:$MAC_PROXY_PORT
cd $PI_DIR
if [ -d $PI_ENV ]; then $PI_MAMBA env update -y -n cine -f environment.yml; else $PI_MAMBA env create -y -f environment.yml; fi
BUILD=~/miniforge3/envs/cine-build
if [ $LEAN = 1 ] && ! command -v g++ >/dev/null; then
  $PI_MAMBA create -y -p \$BUILD -c conda-forge gxx_linux-aarch64 make
  export CC=\$(ls \$BUILD/bin/*-linux-gnu-gcc) CXX=\$(ls \$BUILD/bin/*-linux-gnu-g++) PATH=\$BUILD/bin:\$PATH
fi
# 2.3 GB of RAM, no swap, and the arm service on the same board: compile one file at a time
# (parallel C++ jobs used up the memory and hung the board)
[ $LEAN = 1 ] && export CMAKE_BUILD_PARALLEL_LEVEL=1 MAKEFLAGS=-j1
$PI_ENV/bin/pip install -e ".$EXTRA"
if [ $LEAN = 1 ]; then
  rm -rf \$BUILD
  $PI_MAMBA clean -a -y >/dev/null
  $PI_ENV/bin/pip cache purge >/dev/null || true
  df -h ~ | tail -1
fi
$PI_ENV/bin/python -c "import pinocchio, pydantic; print('pinocchio', pinocchio.__version__, 'pydantic', pydantic.VERSION)"
REMOTE
