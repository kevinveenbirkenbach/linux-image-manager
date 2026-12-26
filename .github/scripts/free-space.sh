#!/bin/bash
set -euo pipefail
folder="${1:?pass the folder that the build fills}"
needed="${2:?pass the gigabytes that the build needs}"

bytes=$(df --output=avail --block-size=1 "$folder" | tail -n 1)
free=$((bytes / 1000000000))
if ((free < needed)); then
  echo "::error::Too little free space: $folder has $free GB, the build needs $needed GB."
  exit 1
fi
echo "Enough free space: $folder has $free GB, the build needs $needed GB."
