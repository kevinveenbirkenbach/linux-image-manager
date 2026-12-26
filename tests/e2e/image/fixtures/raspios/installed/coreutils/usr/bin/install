#!/bin/sh
[ "$1 $2" = "-d -m" ] && [ $# -gt 3 ] || exit 1
mode=$3
shift 3
mkdir -p "$@" && chmod "$mode" "$@"
