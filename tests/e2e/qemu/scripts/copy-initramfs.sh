#!/bin/sh

set -eu

cp "${2:?update-initramfs passes the version and the initramfs}" /boot/firmware/initramfs8
