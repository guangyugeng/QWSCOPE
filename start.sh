#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
export OTEL_SDK_DISABLED=false HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
exec .venv/bin/python server.py "$@"
