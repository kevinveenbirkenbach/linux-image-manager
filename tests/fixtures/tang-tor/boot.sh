#!/bin/sh
# shellcheck source=/dev/null
. "$1"
# shellcheck source=/dev/null
. "$2"
if command -v run_hook > /dev/null; then run_hook; fi
