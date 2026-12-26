#!/bin/sh
new='' home='' move=no
while [ $# -gt 1 ]; do
  case "$1" in
    -l) new=$2; shift ;;
    -d) home=$2; shift ;;
    -m) move=yes ;;
    *) exit 2 ;;
  esac
  shift
done
login=$1
case "$login" in
  '' | -*) exit 2 ;;
esac
if ! grep -q "^$login:" /etc/passwd; then
  echo "usermod: user '$login' does not exist" >&2
  exit 6
fi
if [ -n "$new" ] && grep -q "^$new:" /etc/passwd; then
  echo "usermod: user '$new' already exists" >&2
  exit 9
fi
if [ -n "$home" ]; then
  old=$(sed -n "s/^$login:.*:\([^:]*\):[^:]*$/\1/p" /etc/passwd)
  if [ "$move" = yes ] && [ -d "$old" ]; then
    if [ -e "$home" ]; then
      echo "usermod: directory $home exists" >&2
      exit 12
    fi
    mv "$old" "$home" || exit 12
  fi
  sed -i "s|^\($login:.*:\)[^:]*\(:[^:]*\)$|\1$home\2|" /etc/passwd
fi
[ -n "$new" ] || exit 0
sed -i "s/^$login:/$new:/" /etc/passwd /etc/shadow
sed -i "s/\([:,]\)$login\(,\|$\)/\1$new\2/" /etc/group
