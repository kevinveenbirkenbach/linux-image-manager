---
name: lim-rescue
description: >
  Repair a lim-encrypted device's disk from this machine: unlock it, open a
  shell inside, close everything again. Trigger on "System reparieren",
  "rescue the Pi", "chroot into the image", or a device that no longer boots.
---

Help the user repair a plugged-in lim disk from a shell inside it.

1. Run the `lim-select-device` skill to identify the plugged-in disk.
2. Hand over, for the user's own terminal, the window for typed commands:

   ```text
   lim --type chroot
   ```

   lim asks for the disk, opens it and starts a shell, which is a terminal
   inside the system on that disk; the user types the passphrase into lim. When
   this machine cannot run the programs of the image, lim offers to install
   qemu-user-static first. The repair happens in that shell. A user who does not
   know what to do there types `exit` and asks for help first.
3. When the user leaves the shell with `exit`, lim unmounts and locks the disk
   again. Ask for `lsblk` once more: below the disk no line of the type `crypt`,
   which is the opened encrypted part, and no folder in the last column may
   remain. If one does, the disk stays plugged in. Folders come first: the user
   closes every window and program that uses the folder and runs `sudo umount`
   with its path. When no folder is left but the line `crypt` is, the warning
   that lim printed names the command that closes it, `cryptsetup close` with a
   name. The user runs it with `sudo` in front, and `lsblk` shows whether it
   helped.
