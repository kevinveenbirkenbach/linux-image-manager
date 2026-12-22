---
name: lim-setup-device
description: >
  Set up a new encrypted device (Raspberry Pi, mini-PC, server) with lim
  from a hardware profile. Trigger on "neues Gerät einrichten", "Pi
  aufsetzen", "flash a device", or setting up hardware with lim.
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

If the chosen profile's command is not `guided`, stop here: name that
command (`sudo lim --type <command>`) and that the user runs it in their own
terminal. For the x86 mini-PC profile also say that lim encrypts Raspberry
Pi images only today, so this device stays unencrypted.

## 3. Device

Run the `lim-select-device` skill; it returns the target's by-id path and
the kernel name lim asks for.

## 4. Hand-over

Print, for the user to run in their own terminal:

```text
sudo lim --type guided --profile <profile>
```

Tell them what lim asks, in this order:

1. Enter to start, then `y` to continue.
2. The device name from step 3, twice: once to select the disk, once under
   the plan.
3. The hostname from step 1. When an unlock record for it exists, lim asks
   whether to replace it: `y` only when this same device is flashed again,
   otherwise another hostname.
4. The login user from step 1, its password and the path of the SSH public
   key.
5. On a machine that cannot run ARM programs yet: `y` to install
   qemu-user-static.
6. After the download, for cryptsetup: `YES` in capital letters and the LUKS
   passphrase.

## 5. Unlock

When the user reports that lim finished, name the saved unlock record,
which is the hostname they gave, and hand over to the `lim-unlock` skill for
the first boot.
