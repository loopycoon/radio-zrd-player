#!/bin/sh
# Private user-only Python environment on the already provisioned Ubuntu VPS.
# No system packages are installed or upgraded.
set -eu
umask 077
[ "$(id -un)" = zrd-deploy ]
cd "$(dirname "$0")/.."
base="$HOME/radio-zrd"
pip_wheel=$(find "$base/runtime/usr/share/python-wheels" -name 'pip-*.whl' -print -quit)
test -f "$pip_wheel"
PYTHONPATH=$pip_wheel "$base/venv/bin/python" -m pip --disable-pip-version-check install \
    --only-binary=:all: --no-input --no-cache-dir --quiet -r infra/requirements.lock.txt
PYTHONPATH=$pip_wheel "$base/venv/bin/python" -m pip --disable-pip-version-check check
