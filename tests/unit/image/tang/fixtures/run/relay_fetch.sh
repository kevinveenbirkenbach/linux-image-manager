#!/bin/sh
set -eu
. "$1" # nocheck: coding.shell-lint -- the library under test comes as $1
export LIM_DIR="$2"
export LIM_RUN="$3"
relay_url="$4"
direct_url="$5"

fetch_both() {
    curl -s -o /dev/null --max-time 5 "$relay_url" || true
    curl -s -o /dev/null --max-time 5 "$direct_url" || true
}

lim_tang_unlock_start fetch_both
wait
