#!/bin/sh
echo "${0##*/} $*" >> "$CHANGES"
[ "${0##*/}" != "$FAILING" ]
