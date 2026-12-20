#!/bin/bash
set -euo pipefail

: "${1:?pass the initramfs image to list}"
cat -- "$1"
