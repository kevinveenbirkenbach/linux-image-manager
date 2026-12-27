#!/bin/bash
set -euo pipefail

: "${2:?pass -l and the initramfs image to list}"
cat -- "$2"
