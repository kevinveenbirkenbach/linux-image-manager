#!/bin/sh
[ "${2#-}" = "$2" ] || exit 64
grep "^$2:" "/etc/$1" || exit 2
