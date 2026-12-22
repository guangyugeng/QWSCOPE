#!/bin/sh
set -eu
: "${GYM_STAGING_DIR:?provide a staging-only prompt directory}"
test -f ./prompts/system.md
test -d "$GYM_STAGING_DIR"
tmp=$(mktemp "$GYM_STAGING_DIR/.candidate.XXXXXX")
trap 'rm -f "$tmp"' EXIT
cp ./prompts/system.md "$tmp"
mv "$tmp" "$GYM_STAGING_DIR/system.md"
