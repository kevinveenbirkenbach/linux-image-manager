#!/bin/sh
while [ "$1" != --HiddenServiceDir ]; do
  shift || exit 1
done
echo "stand-in private key onion" > "$2/hs_ed25519_secret_key"
printf '%056d.onion\n' 0 | tr 0 a > "$2/hostname"
