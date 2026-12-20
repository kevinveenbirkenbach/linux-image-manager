#!/bin/bash

set -euo pipefail

KIND="${1:?set the report kind}"
PAYLOAD="$(tr -d '\n')"
printf 'LIM_E2E_WATCHER %s %s\n' "$KIND" "$PAYLOAD" > /dev/console
