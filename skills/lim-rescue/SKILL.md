---
name: lim-rescue
description: >
  Repair a lim-encrypted device's disk from this machine: unlock it, open a
  shell inside, close everything again. Trigger on "System reparieren",
  "rescue the Pi", "chroot into the image", or a device that no longer boots.
---

Help the user repair a plugged-in lim disk from a shell inside it.

1. Run the `lim-select-device` skill to identify the plugged-in disk.
2. Check that this machine has `/usr/bin/qemu-arm-static`, because lim copies
   it into the image and opens no shell without it. The package
   qemu-user-static brings it; the user installs it when it is missing.
3. Hand over, for the user's own terminal:

   ```text
   lim --type chroot
   ```

   lim asks for the device, unlocks LUKS, mounts the partitions and opens a
   shell inside the image; the user types the passphrase into lim. The
   repair happens in that shell.
4. When the user leaves the shell, lim unmounts and locks the disk again. If
   the last command in that shell failed, lim ends with `Command failed`; the
   clean-up ran all the same. Ask for `lsblk` once more: no LUKS mapper and no
   mount that lim opened may remain. If one does, name it and stop before the
   disk is unplugged.
