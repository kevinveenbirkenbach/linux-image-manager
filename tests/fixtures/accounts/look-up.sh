#!/bin/sh
for wanted; do :; done
found=$(grep "^${0##*/} $wanted " "$ACCOUNTS") || exit 2
echo "${found##* }"
