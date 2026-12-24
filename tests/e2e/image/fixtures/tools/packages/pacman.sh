#!/bin/sh
echo "pacman $*" >> /var/log/lim-e2e-tools.log
case " $* " in
  *" -S"*) grep -qx archlinuxarm /etc/pacman.d/gnupg/trusted ;;
esac
