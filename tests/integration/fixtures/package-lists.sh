#!/bin/bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
plain_lists=(-o Acquire::GzipIndexes=false)
apt-get "${plain_lists[@]}" update -qq >/dev/null
apt-get install -y -qq --no-install-recommends python3 >/dev/null

if command -v gpgv >/dev/null; then
  echo "This system has gpgv, so it does not show the case without it." >&2
  exit 1
fi
exec python3 -m tests.integration.fixtures.signed_lists
