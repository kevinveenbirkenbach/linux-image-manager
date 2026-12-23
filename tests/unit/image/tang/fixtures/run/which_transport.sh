#!/bin/sh
set -eu
. "$1" # nocheck: coding.shell-lint -- the library under test comes as $1
export LIM_DIR="$2"
lim_wg_up() { echo wireguard; }
lim_tor_up() { echo tor; }
lim_tang_transport_up
