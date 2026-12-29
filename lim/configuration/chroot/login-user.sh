#!/bin/bash
set -euo pipefail
target="$1"
if number=$(id -u "$target" 2>/dev/null) && ((number < 1000 || number > 60000)); then
  echo "$target is an account of the system itself, so it cannot be the login user." >&2
  exit 1
fi
for old in pi alarm; do
  id "$old" >/dev/null 2>&1 || continue
  [ "$old" = "$target" ] && continue
  id "$target" >/dev/null 2>&1 && continue
  usermod -l "$target" "$old"
  usermod -d "/home/$target" -m "$target"
  if getent group "$old" >/dev/null && ! getent group "$target" >/dev/null; then
    groupmod -n "$target" "$old"
  fi
  break
done
id "$target" >/dev/null 2>&1 || useradd -m -s /bin/bash "$target"
install -d -m 700 "/home/$target/.ssh"
printf '%s\n' "$2" > "/home/$target/.ssh/authorized_keys"
chmod 600 "/home/$target/.ssh/authorized_keys"
chown -R "$target:" "/home/$target/.ssh"
passwd -l root
install -d -m 750 /etc/sudoers.d
printf '%s ALL=(ALL:ALL) ALL\n' "$target" > "$3"
chmod 440 "$3"
