#!/bin/sh
echo "${0##*/} $*" >> "$CHANGES"
[ "${0##*/}" != "$FAILING" ] || exit 1
case "${0##*/} $1" in
  "usermod -l") sed -i "s/^id $3 /id $2 /" "$ACCOUNTS" ;;
  "groupmod -n") sed -i "s/^getent $3 /getent $2 /" "$ACCOUNTS" ;;
esac
