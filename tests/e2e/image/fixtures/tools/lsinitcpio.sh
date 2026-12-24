#!/bin/sh
echo "lsinitcpio $*" >> /var/log/lim-e2e-tools.log
echo usr/bin/dropbear
echo root/.ssh/authorized_keys
if grep -q '^HOOKS=(.* tor ' /etc/mkinitcpio.conf; then
  echo usr/bin/tor
  echo etc/tor/onion/hs_ed25519_secret_key
fi
