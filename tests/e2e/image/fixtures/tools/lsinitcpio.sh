#!/bin/sh
echo "lsinitcpio $*" >> /var/log/lim-e2e-tools.log
busybox cpio -t < "$1"
