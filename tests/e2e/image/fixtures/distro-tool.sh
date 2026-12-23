#!/bin/sh
echo "${0##*/} $*" >> /var/log/lim-e2e-tools.log
if [ "${0##*/}" = mkinitcpio ]; then
  # Exception: vfat keeps times in steps of two seconds, so a faster rebuild looks untouched.
  busybox sleep 2
  busybox cp /var/log/lim-e2e-tools.log /boot/initramfs-linux.img
fi
