#!/bin/sh
echo "${0##*/} $*" >> /var/log/lim-e2e-tools.log
case "${0##*/}" in
  mkinitcpio)
    # Exception: vfat keeps times in steps of two seconds, so a faster rebuild looks untouched.
    busybox sleep 2
    busybox cp /var/log/lim-e2e-tools.log /boot/initramfs-linux.img
    ;;
  lsinitcpio)
    echo usr/bin/dropbear
    echo root/.ssh/authorized_keys
    ;;
esac
