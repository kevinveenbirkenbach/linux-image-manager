---
name: lim-key-lost
description: >
  Find out which other key still opens a disk made with lim when a passphrase,
  an SSH key or the key host is lost or stolen, and replace the lost one.
  Trigger on "Passwort vergessen", "Passphrase weg", "SSH-Schlüssel verloren",
  "Laptop gestohlen", "I forgot the passphrase", "lost my SSH key", or a key
  that somebody else may have.
---

An encrypted disk can have several keys, and each one opens it alone. Find out
which one is left, then replace the lost one. Answer in the person's language,
ask one question at a time, and explain a technical word where it first
appears. Every command below is for the person's own terminal; never run one
yourself. Never ask for a passphrase, a private key or the content of an
unlock record: ask only whether the person has it. "As root" means with the
rights of the administrator: `sudo` stands in front of each line.

## 1. What is lost, and what is left?

Ask in this order:

1. Which key is gone: the passphrase, the SSH key (the file that lets a
   computer reach the device from afar), or the key host (the second machine
   that opens the device by itself at each start)?
2. Can somebody else have it now, because a computer was stolen or a note was
   seen? Then it is not lost but stolen. Say so: it has to be replaced even when
   everything still works.
3. Is the disk open at this moment, because the device runs or the folder shows
   its files? Then ask that nobody switches it off or closes it before a new
   key works, and copy the most important files to another place first.

Nothing is erased while the person is unsure about one of these answers.

## 2. The SSH key is gone

The disk opens with the passphrase, typed at the device itself with a screen
and a keyboard. Then:

1. Make a new key: `ssh-keygen -t ed25519 -f ~/.ssh/<new file>`. It makes two
   files; only the one that ends in `.pub` is ever passed on.
2. Ask whether other people unlock this device with keys of their own, and
   collect their `.pub` files. Then run the `lim-boot-update` skill and say that
   the person asks for `--replace-authorized-keys` and for
   `--authorized-key ~/.ssh/<new file>.pub` first, then once more for each of the
   others. From then on only these keys are let in, and lim uses the new one.
3. The login after the start often uses the same key. Its list is the file
   `~/.ssh/authorized_keys` on the device, one key in each line. The person logs
   in at the device with screen and keyboard and adds the line of the new `.pub`
   file. A stolen key is taken out of the list at once, a lost one after step 4.
   When the new file has a name of its own, the login names it:
   `ssh -i ~/.ssh/<new file> <login>@<device>`.
4. Try the new key once with the next start, through the `lim-unlock` skill.

A stolen laptop also took the saved unlock records. On a new computer the
person types the passphrase at the device itself. The update of step 2 saves a
new record there when the device can be unlocked over Tor. When lim says
"nothing to record or pin", there is none: the passphrase is still typed at the
device, and step 4 tries the login of step 3 instead. Whoever wants to unlock
from afar also asks for `--add-tor-unlock` in step 2.

## 3. The key host is gone

The disk opens with the passphrase, through the `lim-unlock` skill or at the
device. Then run the `lim-boot-update` skill and say that the person asks for
`--remove-tang-unlock`: it takes the key of the old key host out of the disk.
From then on the device waits for the passphrase after each start, until it
gets a new key host.

A key host that was stolen can still open the disk of a device that somebody
also holds. Take its key out today.

## 4. The passphrase is gone

First search together, one question after the other: a password manager, a
paper, a second passphrase, Caps Lock, a keyboard that puts letters in other
places. When a device refuses the passphrase at its own keyboard, try it from
another computer as well, through the `lim-unlock` skill. Then go through the
cases below. "I don't know" means looking, not no.

**A key file.** A data disk that a computer opens by itself at each start has
one there: the line of the disk in `/etc/crypttab`, the list of the disks to
open, names it. With it the person adds a new passphrase on that computer, by
the step "A New Passphrase" of the README:
<https://github.com/kevinveenbirkenbach/linux-image-manager#a-new-passphrase>.
First the copy, see "Copy first" below. Then as root, with the names from "Which
disk?":

```bash
cryptsetup luksAddKey --key-file <key file> /dev/sdX1 &&
cryptsetup open --test-passphrase /dev/sdX1
```

The first line asks twice for the new passphrase, the second one tries it; no
message means that it opens the disk. For a RAID1 run both lines for each of its
two disks, each with its own key file.

**The key host.** It opens the disk only during the start, and lim has no way to
add a new passphrase with it. The device starts only as long as the key host
answers. Copy all files to another place while it runs, and open some of them
there. Only when they are complete, set the device up again with the
`lim-setup-device` skill: that erases the disk.

**No key, but the disk is open right now.** Copy all files to another place
before it is closed or switched off. After that it does not open again.

**None of these, and the search found nothing.** Say it as it is: "Nobody can
open this disk any more, also not the makers of lim. That is what the
encryption is for." Ask for a backup of the files. When there is none, what was
on the disk is lost, unless the passphrase turns up later: whoever still hopes
for that keeps the disk and takes another one.

## 5. The passphrase was stolen

It still opens the disk, for the thief as well. First the copy, see "Copy first"
below. Then by the same step of the README, as root:

```bash
cryptsetup luksAddKey /dev/sdX1 &&
cryptsetup open --test-passphrase /dev/sdX1 &&
cryptsetup luksRemoveKey /dev/sdX1
```

The first line asks for the old passphrase, then twice for the new one. The
second one tries the new one; no message means that it opens the disk. The last
one asks for the old one, which then stops working. When a line fails, the next
ones do not run, and the old passphrase still opens the disk: say so, and find
the reason before the next try. For a RAID1 run all three lines for both disks,
else the other half still opens. The same goes for every other disk with that
passphrase. An image that `lim --type backup` made before opens with the old one
for ever: make a new image and delete the old one.

## Copy first

These commands change the keys of the disk. Before the first one, name
`lim --type backup`: it copies a whole disk that is closed into an image file on
another disk. A disk that is open stays open, and the person copies its files to
another place instead. Go on without a copy only when the person says so in
words.

## Which disk?

`/dev/sdX1` stands for the line that `lsblk -o NAME,SIZE,MODEL,FSTYPE` marks as
`crypto_LUKS`, which means encrypted. Its name is different on each machine: a
data disk made by `single` has it on its first part, such as `/dev/sdb1`, a
RAID1 on the whole disk, such as `/dev/sdb`, and a running Raspberry Pi on the
second part of its card, `/dev/mmcblk0p2`, or of its SSD, such as `/dev/sda2`.
Compare size and model with the disk the person means. The commands run on the
machine the disk is plugged into, for a running Raspberry Pi on the Pi itself.
In `/etc/crypttab` a disk stands with its UUID, a long number: `lsblk -o
NAME,UUID` shows which disk has it.
