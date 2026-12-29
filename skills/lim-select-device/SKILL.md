---
name: lim-select-device
description: >
  Identify the disk a lim task works on by its /dev/disk/by-id/ path and
  resolve the kernel name lim asks for. Used by lim-setup-device, lim-rescue
  and lim-boot-update; trigger on "welches Laufwerk", "which disk is the Pi".
---

Find the one disk the user means, so the lim task that called this skill can
hand its name to lim. This skill writes nothing and runs no lim command.

1. Ask whether the disk is plugged into this machine already. If not, show
   `lsblk -o NAME,SIZE,TYPE,MODEL`, ask the user to plug it in and show the list
   again: the new line is the disk. If it is, show the list once.
2. Ask for the disk as a `/dev/disk/by-id/` path: the name made of its maker,
   model and serial number, which stays the same on every machine. When the user
   gives a kernel name such as `/dev/sda`, list the matching by-id paths (`ls -l
   /dev/disk/by-id/`) and ask again. When the user does not know such names,
   take the new line of step 1. When there is none, because the disk was plugged
   in already, ask them to eject it in the file manager first (a disk that lim
   opened: `lim --type umount`), then to unplug it, and do step 1 again. When it
   cannot be ejected, leave it in. In every case ask one question, "Is this the
   disk you mean?", with its size and its model, then look up the path yourself.
   The list shows less than the label: 64 GB stand there as about 59G, 4 TB as
   3.6T. When a size is far from the label, stop: it is another disk, or the
   adapter does not read this one.
3. Resolve the chosen path with `readlink -f` and give the calling skill
   both: the by-id path and the kernel name, which lim asks for.

Before lim erases a disk or rewrites its boot partition, it refuses the disk
of the running system and any other disk in use, prints the plan, asks for the
typed device name and checks again that the disk is still the same and still
free. Do not repeat or replace these checks.
`lim --type chroot` prints no plan: for that command, compare size and model
of the disk with the user before you pass its name on.
