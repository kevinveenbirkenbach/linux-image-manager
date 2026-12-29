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
ask for one thing at a time and wait for the answer. A message holds one
question mark at most and no question with "and" between two things: first "Is
everything copied?", and in the next message "Do some of the copied files open
there?" Explain a technical word where it first appears. Every command below is
for the person's own terminal, the window for typed commands; never run one
yourself. Never ask for a passphrase (the long password that opens the disk), a
private key or the content of an unlock record (the file in which lim keeps how
to reach a device): ask only whether the person has it. "As root" means with the
rights of the administrator: `sudo` stands in front of each line. Say so when
you first write it. It never stands in front of `lim`, which asks for these
rights itself. These rules stay in force in every skill you go on to.

## 1. What is lost, and what is left?

Ask in this order:

1. Which key is gone, or what was on the thing that is gone: the passphrase, the
   SSH key (the file that lets a computer reach the device from afar), or the
   key host (the second machine that opens the device by itself at each start)?
2. Can somebody else have it now, because a computer was stolen or a note was
   seen? Then it is not lost but stolen. Say so: it has to be replaced even when
   everything still works.
3. Is the disk open at this moment, because the device runs or the folder shows
   its files? Then the most important files are copied to another place first;
   ask when that is done, and in the next message whether they open there. When
   the passphrase is gone, ask that nobody switches it off or closes it before a
   new key works. Whoever still has the passphrase can switch it off after the
   copy.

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
device. Then the key of the old key host comes out of the disk. lim does this
only on a disk that is plugged into the computer lim runs on, not over the
network: the person switches the device off and plugs its card or disk into that
computer. Run the `lim-boot-update` skill for this disk and say that the person
asks for `--remove-tang-unlock`. lim names what it takes out, `Removing 1 Clevis
keyslot(s)`: that is the key of the key host. This line only announces it. The
key is out when lim ends without an error. When lim says instead that `removing
the old Clevis keyslot(s)` failed, the key host can still open the disk. The
same message names the numbers of its keys, called slots, and prints two whole
commands with the name of the disk in them. The person copies them from there
and runs them as root:

- `clevis luks list -d <disk>` shows each slot that is left with the address of
  its key host.
- `clevis luks unbind -d <disk> -s <slot>` removes one. `<slot>` is a number
  from the message, and only one that the list shows with the old key host.

It is done when the list no longer shows that key host. From then on the device
waits for the passphrase after each start, until it gets a new key host.

A key host that was stolen can still open the disk of a device that somebody
also holds. Take its key out today.

## 4. The passphrase is gone

1. Search together, one place in each message, and wait for the answer:
   - "Is it in a password manager, a program that keeps passwords, also the one
     in a browser?"
   - "Is it on a paper?"
   - "Is there a second passphrase that could fit?"
   - "Could Caps Lock or another keyboard have changed the letters?" Say nothing
     more in this message. Only when the person has a passphrase that the device
     refuses at its own keyboard, try it from another computer as well, through
     the `lim-unlock` skill.

   "I don't know" means looking, not no.
2. Nothing found: ask "Does the disk or the device open at its start by itself,
   without anybody typing the passphrase?" Never leave this question out, also
   not when the disk is open right now and everything is copied: a yes means
   that there is still a key.
3. Go on by the answer:
   - Yes, and it is a data disk: see "A key file".
   - Yes, and it is a device such as a Raspberry Pi: see "The key host".
   - No, and the disk is open: see "No key, but the disk is open right now".
   - No, and the disk is closed: see "None of these".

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
answers. Let the person copy all files to another place while it runs, and wait
until that is done. Then ask whether some of them open there. Only after a yes
may it be switched off; then set it up again with the `lim-setup-device` skill,
which erases the disk.

**No key, but the disk is open right now.** Only after a no in step 2. Let the
person copy all files to another place before it is closed or switched off, and
wait until that is done. Then ask whether some of them open there. Once closed,
the disk does not open again.

**None of these.** The disk is closed and the search found nothing. Say it as it
is: "Nobody can open this disk any more, also not the makers of lim. That is
what the encryption is for." Ask for a backup of the files. When there is none,
what was on the disk is lost, unless the passphrase turns up later: whoever
still hopes for that keeps the disk and takes another one.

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
else the other half still opens. When that is done, ask whether another disk has
the same passphrase; the same goes for each of them. Then ask whether an image
that `lim --type backup` made before still lies somewhere, also an old one: it
opens with the old passphrase for ever. Make a new image and delete each of the
old ones.

## Copy first

These commands change the keys of the disk, so a copy comes before the first
one:

- The disk is closed: `lim --type backup` copies the whole disk into an image
  file on another disk. The copy is good when lim ends with "The backup is
  complete".
- The disk is open: it stays open, and the person copies its files to another
  place. Then ask: "Do the copied files open at the other place?"

Go on without a copy only when the person says so in words.

## Which disk?

`/dev/sdX1` stands for the line that `lsblk -o NAME,SIZE,MODEL,FSTYPE` marks as
`crypto_LUKS`, which means encrypted. Its name is different on each machine: a
data disk made by `single` has it on its first part, such as `/dev/sdb1`, a
RAID1 on the whole disk, such as `/dev/sdb`, and a running Raspberry Pi on the
second part of its card, `/dev/mmcblk0p2`, or of its disk, such as `/dev/sda2`.
Compare size and model with the disk the person means, and ask only: "Is this
the disk you mean?" The commands run on the machine the disk is plugged into,
for a running Raspberry Pi on the Pi itself. In `/etc/crypttab` a disk stands
with its UUID, a long number: `lsblk -o NAME,UUID` shows which disk has it.
