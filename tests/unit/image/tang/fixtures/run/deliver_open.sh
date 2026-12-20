#!/bin/sh
set -eu
. "$1" # nocheck: coding.shell-lint -- the library under test comes as $1
export LIM_DIR="$2"
export LIM_DONE_MARKER="$3"
lim_tang_deliver_open
