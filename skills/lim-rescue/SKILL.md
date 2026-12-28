---
name: lim-rescue
description: >
  Repair a lim-encrypted device's disk from this machine: unlock it, open a
  shell inside, close everything again. Trigger on "System reparieren",
  "rescue the Pi", "chroot into the image", or a device that no longer boots.
---

Help the user repair a plugged-in lim disk from a shell inside it.

1. Run the `lim-select-device` skill to identify the plugged-in disk.
2. Hand over, for the user's own terminal:

   ```text
   lim --type chroot
   ```

   lim asks for the disk, unlocks LUKS, mounts the partitions and opens a
   shell inside the image; the user types the passphrase into lim. When this
   machine cannot run the programs of the image, lim offers to install
   qemu-user-static first. The repair happens in that shell. A user who does not
   know what to do there types `exit` and asks for help first.
3. When the user leaves the shell with `exit`, lim unmounts and locks the disk
   again. Ask for `lsblk` once more: no LUKS mapper and no mount that lim
   opened may remain. If one does, name it and stop before the disk is
   unplugged.
