---
name: lim-unlock
description: >
  Unlock a lim-encrypted device that waits at boot, over Tor or SSH. Trigger
  on "Pi entsperren", "unlock the box", "Gerät hängt beim Booten", or a lim
  device waiting for its LUKS passphrase.
---

Help the user unlock one waiting device with its saved unlock record.

1. Ask which device: its record name, the hostname given when it was set up. The
   hostname is the name of the device in the network.
2. List the saved records with `ls ~/.config/lim/unlocks/`; the record `pi4`
   is the file `pi4.json`. When the name is not among them, show the list and
   ask again. A device without a record has no pinned host key, so lim
   refuses it: say so, and that the passphrase can still be typed at the device
   itself with a screen and a keyboard. Stop.
3. Hand over, for the user's own terminal, the window for typed commands:

   ```text
   lim --type remote-unlock
   ```

   lim numbers the same records: the user picks the one from step 1, keeps the
   saved address with Enter or types the device's IP address, the number the
   router shows for it, and types the passphrase of the disk into lim, never
   into the chat. A saved address that ends in `.onion` leads through Tor, a
   network that reaches the device from anywhere, and needs two programs on this
   machine: tor, which has to run, and torsocks, which sends the connection of
   lim through it.
4. After the right passphrase the connection closes, the device continues to
   boot and lim ends with `took the passphrase`. A failure message is the answer
   to read, not to retry blindly. The host key is how the device proves who it
   is. When lim says that it does not match, stop: another machine may be
   answering, so never delete the saved key to get past it. Go on with "Stop:
   the host key does not match" in the `lim-not-starting` skill.
