---
name: lim-setup-device
description: >
  Set up a new device with lim from a hardware profile: an encrypted
  Raspberry Pi today; for a mini-PC or a RAID1 server it names the right lim
  command. Trigger on "neues Gerät einrichten", "Pi aufsetzen", "flash a
  device", or setting up hardware with lim.
---

Guide the user through setting up one device with lim. lim does every
check and every write; this skill only picks the profile, finds the device
and hands over the command. Never type into lim for the user and never run
it yourself.

## 1. Profile

Run `lim --type profiles` (no root). Offer each listed profile as a choice,
with its command, architecture, image and layout, and propose its answers
(hostname, login user) before asking anything else. The user may change
the proposed answers; note them for step 4.

## 2. Command

If the chosen profile's command is not `guided`, the way ends here: name that
command (`lim --type <command>`) and that the user runs it in their own
terminal. lim erases the disks it is given, and the installer of a mini-PC later
erases the disk inside it. Before you name the command, name each of these disks,
for a RAID1 both, and ask whether anything on it is still needed. If so, or if
the user does not know, stop until the user has a copy of every such disk and has
opened it.

- x86 mini-PC: lim encrypts Raspberry Pi images only today, so this device
  stays unencrypted. lim asks for the image again; the profile's is an
  installer, so it belongs on a USB stick that the mini-PC then boots.
- RAID1 server: lim turns two disks into one encrypted volume. It
  installs no operating system.

## 3. Device

Run the `lim-select-device` skill; it returns the target's by-id path and
the kernel name lim asks for.

## 4. Hand-over

Ask whether anything on this disk is still needed. If so, stop until the user
has a copy and has opened it: lim erases the disk.

Print, for the user to run in their own terminal:

```text
lim --type guided --profile <profile>
```

Tell them what lim asks, in this order:

1. Their sudo password, because lim starts itself again as root.
2. `y` to continue.
3. On a machine that cannot run ARM programs yet: `y` to install
   qemu-user-static.
4. The device name from step 3, twice: once to select the disk, once under
   the plan.
5. The hostname from step 1. When an unlock record for it exists, lim asks
   whether to replace it: `y` only when this same device is flashed again,
   otherwise another hostname. lim also asks for another one when it differs
   from a saved record's name only in case.
6. The login user from step 1, its password twice, and the path of the SSH
   public key, such as `~/.ssh/id_ed25519.pub`.
7. The new passphrase of the disk, twice. It is the last question: from then
   on lim works alone.

An answer lim cannot use is asked again. A wrong name under the plan ends lim
before it writes anything.

The disk stays plugged in until lim has finished: lim checks it again before
it writes and stops when it was unplugged, swapped or taken into use.

## 5. Unlock

When the user reports that lim finished, ask for everything lim printed after
the last `Running:` line that ends in `chpasswd`; near its end stands
`Encrypted Linux image is ready`. The lines before it hold the user's SSH
public key with its comment, so do not ask for them. lim finishes the image
even when it could not save how to unlock it, so neither the end of the run
nor a record of that name is a proof. Go on only when lim printed both `Saved
unlock target` and `Pinned the initramfs host key` there: name the saved
unlock record, which is the hostname they gave, and hand over to the
`lim-unlock` skill for the first boot.

When one of the two is missing, show the warning lim printed instead and
follow it. When it says that another run saved the record, the disk has to be
set up again with another hostname. When it names no command, run the
`lim-boot-update` skill on the same disk with `--add-tor-unlock`: lim then
saves and pins the record again.
