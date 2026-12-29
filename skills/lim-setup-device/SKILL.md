---
name: lim-setup-device
description: >
  Set up a new device with lim from a hardware profile: an encrypted
  Raspberry Pi today; for a mini-PC or a RAID1 server it names the right lim
  command. Trigger on "neues Gerät einrichten", "Pi aufsetzen", "flash a
  device", or setting up hardware with lim.
---

Guide the user through setting up one device with lim. lim does every check and
every write; this skill only picks the profile, finds the device and hands over
the command. Never type into lim for the user and never run it yourself. Ask for
one thing at a time and wait for the answer. A message holds one question mark
at most. Explain a technical word where it first appears, in half a sentence.

## 1. Profile

Run `lim --type profiles` yourself: it needs no root and changes nothing. A
profile holds the answers that lim needs for one kind of device. Offer each
listed profile as a choice, with its command, architecture, image and layout,
and ask which one the device is as the only question of that message, unless the
user has said it already. Then propose its answers (the hostname, which is the
name of the device in the network, and the login user) before asking anything
else. The user may change the proposed answers; note them for step 4.

A Raspberry Pi that is neither a 4 nor a 5 has no profile, but lim sets it up as
well. Propose the hostname `raspberry-pi` and the login user `pi` and go on with
step 3.

## 2. Command

If the chosen profile's command is not `guided`, the way ends here: name that
command (`lim --type <command>`) and that the user runs it in their own
terminal, the window for typed commands. lim erases the disks it is given, and
the installer of a mini-PC later erases the disk inside it. Before you name the
command, name each of these disks, for a RAID1 both, and ask whether anything on
it is still needed. If so, or if the user does not know, stop until the user has
a copy of every such disk and has opened it. Then run the `lim-select-device`
skill for each disk that lim erases, the USB stick or both disks of the RAID1,
because lim asks for its name.

- x86 mini-PC: lim encrypts Raspberry Pi images only today, so this device
  stays unencrypted. lim asks for the image again; the profile's is an
  installer, so it belongs on a USB stick that the mini-PC then boots.
- RAID1 server: lim turns two disks into one encrypted RAID1: both hold the same
  data. It installs no operating system. lim refuses a disk that is encrypted
  already, such as one of an old RAID1, and prints a command for it that begins
  with `wipefs --all`. That command erases the disk at once and asks nothing.
  Hand it over, with `sudo` in front, which runs it with the rights of the
  administrator, only when the `lim-select-device` skill has just shown that its
  path is the one of this disk or of a part of it, and either the copies have
  opened or the user is sure that nothing on this disk is needed. lim can name a
  part, such as `/dev/sdb1`: `lsblk -o NAME,SIZE,TYPE,PKNAME <path>` then shows
  behind it the disk it belongs to, which must be this one. "I don't know"
  is not sure: then the copy comes first. After the command the user starts lim
  again.
  When lim now refuses the other disk, begin again for that one: its path, and
  its own opened copy or its own sure "not needed". Then start lim once more.

## 3. Device

Run the `lim-select-device` skill; it returns the target's by-id path and
the kernel name lim asks for.

## 4. Hand-over

Ask whether anything on this disk is still needed. If so, stop until the user
has a copy and has opened it: lim erases the disk.

lim also needs an SSH key, a pair of files that opens the device from afar. Ask
whether a file such as `~/.ssh/id_ed25519.pub` exists. When it does not, hand
over `ssh-keygen -t ed25519` first. Only the file that ends in `.pub`, the
public half, is ever passed on.

Print, for the user to run in their own terminal:

```text
lim --type guided --profile <profile>
```

For a Raspberry Pi without a profile the command is `lim --type guided`.

Tell them what lim asks, in this order:

1. Their sudo password, because lim starts itself again as root.
2. `y` to continue. Without a profile lim now asks two questions more: the
   distribution, which is the system to write, `raspios`, and its image,
   `lite64` for a Raspberry Pi 3, 400 or Zero 2 W and `lite32` for an older one.
3. On a machine that cannot run the programs of a Raspberry Pi yet: `y` to
   install qemu-user-static, the helper for that.
4. The device name from step 3, twice: once to select the disk, once under
   the plan.
5. The hostname from step 1. When an unlock record for it exists, the file in
   which lim keeps how to reach a device, lim asks whether to replace it: `y`
   only when this same device is flashed again, otherwise another hostname. lim
   also asks for another one when it differs from a saved record's name only in
   case.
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

When one of the two is missing, show the warning lim printed instead, say in
plain words what it means, and follow it. The host key is how the device proves
who it is, and the initramfs is the small system that asks for the passphrase.
When it says that another run saved the record, the disk has to be set up again
with another hostname. When it names no command, run the `lim-boot-update` skill
on the same disk with `--add-tor-unlock`: lim then saves and pins the record
again.
