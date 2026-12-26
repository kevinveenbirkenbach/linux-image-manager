#!/bin/sh
remove=no
[ "$1" = -r ] && remove=yes && shift
login=$1
case "$login" in
  '' | -*) exit 2 ;;
esac
if ! grep -q "^$login:" /etc/passwd; then
  echo "userdel: user '$login' does not exist" >&2
  exit 6
fi
home=$(sed -n "s/^$login:.*:\([^:]*\):[^:]*$/\1/p" /etc/passwd)
sed -i "/^$login:/d" /etc/passwd /etc/shadow /etc/group
sed -i "s/\([:,]\)$login\(,\|$\)/\1/" /etc/group
[ "$remove" = yes ] || exit 0
if [ -d "$home" ]; then
  rm -r "$home"
else
  echo "userdel: $login home directory ($home) not found" >&2
fi
