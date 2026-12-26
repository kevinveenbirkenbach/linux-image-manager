#!/bin/sh
make=no shell=/bin/sh home=''
while [ $# -gt 1 ]; do
  case "$1" in
    -m) make=yes ;;
    -d) home=$2; shift ;;
    -s) shell=$2; shift ;;
    *) exit 2 ;;
  esac
  shift
done
login=$1
case "$login" in
  '' | -*) exit 2 ;;
esac
[ -n "$home" ] || home=/home/$login
if grep -q "^$login:" /etc/passwd; then
  echo "useradd: user '$login' already exists" >&2
  exit 9
fi
if grep -q "^$login:" /etc/group; then
  echo "useradd: group $login exists - if you want to add this user to that group, use -g." >&2
  exit 9
fi
number=$(cut -d: -f3 /etc/passwd /etc/group | sort -n | tail -n 1)
[ "$number" -ge 1000 ] && number=$((number + 1)) || number=1000
echo "$login:x:$number:$number::$home:$shell" >> /etc/passwd
echo "$login:!:20798:0:99999:7:::" >> /etc/shadow
echo "$login:x:$number:" >> /etc/group
[ "$make" = yes ] || exit 0
if [ -d "$home" ]; then
  echo "useradd: warning: the home directory $home already exists." >&2
else
  mkdir "$home" && chmod 700 "$home" && chown "$number:$number" "$home"
fi
