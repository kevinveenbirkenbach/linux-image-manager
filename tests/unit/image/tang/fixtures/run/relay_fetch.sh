#!/bin/sh
set -eu
. "$1" # nocheck: coding.shell-lint -- the library under test comes as $1
export LIM_DIR="$2"
export LIM_RUN="$3"
relay_url="$4"
direct_url="$5"

fetch_both() {
    for url in "$relay_url" "$direct_url"; do
        if ! curl -s -o /dev/null --max-time 5 "$url"; then
            echo "no answer from $url" >&2
        fi
    done
}

lim_tang_unlock_start fetch_both
wait
