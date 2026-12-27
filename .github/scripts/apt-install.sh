#!/bin/bash
set -euo pipefail
: "${1:?pass the apt packages to install}"

fetch() {
  sudo timeout --kill-after=10 300 apt-get update &&
    sudo timeout --kill-after=10 300 apt-get install -y --download-only "$@"
}

if ! fetch "$@"; then
  echo "The runner's own package mirror is too slow or broken, going on without it."
  sudo sed -i '/priority:1$/d' /etc/apt/apt-mirrors.txt ||
    echo "The list of mirrors could not be changed, trying once more as it is."
  fetch "$@"
fi
sudo apt-get install -y "$@"
