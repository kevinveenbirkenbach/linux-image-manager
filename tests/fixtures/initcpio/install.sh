#!/bin/bash
add_binary() { echo "$1" >> "$BINARY_LOG"; }
add_file() { :; }
add_runscript() { :; }
# shellcheck source=/dev/null
. "$1"
build
