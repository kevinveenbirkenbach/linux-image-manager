#!/bin/sh
if [ "$1 $2" != "-W -f=\${db:Status-Status}" ]; then
  exit 2
fi
shift 2
status=0
for name in "$@"; do
  if [ -f "/var/lib/dpkg/info/$name.control" ]; then
    printf installed
  else
    echo "dpkg-query: no packages found matching $name" >&2
    status=1
  fi
done
exit "$status"
