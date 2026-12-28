---
name: lim-select-device
description: >
  Identify the disk a lim task works on by its /dev/disk/by-id/ path and
  resolve the kernel name lim asks for. Used by lim-setup-device, lim-rescue
  and lim-boot-update; trigger on "welches Laufwerk", "which disk is the Pi".
---

Find the one disk the user means, so the lim task that called this skill can
hand its name to lim. This skill writes nothing and runs no lim command.

1. Ask the user to plug the disk into this machine, then show
   `lsblk -o NAME,SIZE,TYPE,MODEL` so both see the same devices.
2. Ask for the disk as a `/dev/disk/by-id/` path. When the user gives a
   kernel name such as `/dev/sda`, list the matching by-id paths
   (`ls -l /dev/disk/by-id/`) and ask again. When the user does not know such
   names, look at `lsblk` before and after the disk is plugged in: the new line
   is the disk. Let them confirm its size and model, then look up the path
   yourself.
3. Resolve the chosen path with `readlink -f` and give the calling skill
   both: the by-id path and the kernel name, which lim asks for.

Before lim erases a disk or rewrites its boot partition, it refuses the disk
of the running system and any other disk in use, prints the plan, asks for the
typed device name and checks again that the disk is still the same and still
free. Do not repeat or replace these checks.
`lim --type chroot` prints no plan: for that command, compare size and model
of the disk with the user before you pass its name on.
