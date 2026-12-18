#!/bin/bash
set -euo pipefail
: "${1:?pass the apt packages to install}"
sudo apt-get update
sudo apt-get install -y "$@"
