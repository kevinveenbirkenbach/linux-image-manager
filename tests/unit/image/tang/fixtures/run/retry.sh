#!/bin/sh
set -eu
. "$1" # nocheck: coding.shell-lint -- the library under test comes as $1
export LIM_DIR="$2"
export LIM_MAPPER_DIR="$3"
count_file="$4"
tang_at="$5"
passphrase_at="$6"

fake_attempt() {
    count=$(($(cat "$count_file") + 1))
    echo "$count" > "$count_file"
    if [ "$count" -eq "$passphrase_at" ]; then
        : > "$LIM_MAPPER_DIR/$(lim_tang_target_field 3)"
    fi
    [ "$count" -eq "$tang_at" ]
}

lim_tang_retry fake_attempt lim_tang_unlocked 0
