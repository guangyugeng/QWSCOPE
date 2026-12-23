#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
wheels=${AGENTOPS_WHEEL_DIR:-./wheels}
if [ ! -d "$wheels" ]; then
    echo "请按 locked.txt 准备本地 wheels 目录或设置 AGENTOPS_WHEEL_DIR" >&2
    exit 1
fi
export PYTHONUTF8=1
export PIP_CONFIG_FILE=/dev/null
python3.12 -m venv .venv
.venv/bin/python -m pip --isolated install --no-cache-dir --disable-pip-version-check --no-index --only-binary=:all: --find-links "$wheels" -r locked.txt --no-compile
.venv/bin/python -m pip check
.venv/bin/python office_runtime.py
AGENTOPS_OTLP_URL="" .venv/bin/python -m unittest -q
sh office-check.sh --smoke
