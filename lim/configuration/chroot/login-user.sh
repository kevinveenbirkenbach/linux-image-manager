#!/bin/bash
target="$1"
for old in pi alarm; do
  id "$old" >/dev/null 2>&1 || continue
  [ "$old" = "$target" ] && continue
  id "$target" >/dev/null 2>&1 && continue
  usermod -l "$target" "$old"
  usermod -d "/home/$target" -m "$target"
  if getent group "$old" >/dev/null; then
    groupmod -n "$target" "$old"
  fi
  break
done
id "$target" >/dev/null 2>&1 || useradd -m -s /bin/bash "$target"
install -d -m 700 "/home/$target/.ssh"
printf '%s\n' "$2" > "/home/$target/.ssh/authorized_keys"
chmod 600 "/home/$target/.ssh/authorized_keys"
chown -R "$target:$target" "/home/$target/.ssh"
passwd -l root
install -d -m 750 /etc/sudoers.d
printf '%s ALL=(ALL:ALL) ALL\n' "$target" > "$3"
chmod 440 "$3"
cfg=/etc/ssh/sshd_config
if [ -f "$cfg" ] && ! grep -qx 'PasswordAuthentication no' "$cfg"; then
  printf '%s\n' 'PasswordAuthentication no' 'ChallengeResponseAuthentication no' | cat - "$cfg" > "$cfg.lim"
  cat "$cfg.lim" > "$cfg"
  rm "$cfg.lim"
fi
