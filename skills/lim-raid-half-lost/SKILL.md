---
name: lim-raid-half-lost
description: >
  Reach the data of a RAID1 made with lim when one of its two disks is gone,
  and put in a new disk in a safe order. Trigger on "eine Platte ist kaputt",
  "RAID1 nur noch eine Platte", "gespiegelte Platte fehlt", "one disk of my
  RAID1 is missing", "replace a RAID disk", or lim naming "1 of 2 disks".
---

A RAID1 keeps the same data on two disks. One is gone, so the other one now
holds the only copy: every step here protects that disk first. Answer in the
person's language, ask one question at a time, and explain a technical word
where it first appears. Every command below is for the person's own terminal;
never run one yourself, and never ask for a passphrase. "As root" means with
the rights of the administrator: `sudo` stands in front of the command.

The commands come from the README, which stays the place to look them up:
<https://github.com/kevinveenbirkenbach/linux-image-manager#one-disk-of-a-raid1-is-missing>.

## 1. Did the two disks go separate ways?

Ask first: "Was each disk opened on its own, and files saved on both?" When the
answer is yes or "I don't know", stop here: two such halves cannot be joined
again, and trying it can destroy one of them. Never plug in both together. Each
one holds files that the other does not have, so first make the copy of step 3
from each of them, one after the other and each into a file of its own. Without
space for them the same rule counts: only when the person says so in words. Then
open one alone as in step 4, copy its files to another place, close it with `lim
--type umount`, unplug it and do the same with the other one. Only when the
person has opened copied files of both halves is the RAID1 set up again: that
erases both disks.

When the answer is no, say: "Keep it that way."

## 2. Gone or only unplugged?

Ask for the missing disk to be plugged into another port with another cable.
Look at `lsblk -o NAME,SIZE,MODEL,FSTYPE`, which changes nothing, and compare
it with the disks the person can see and touch.

- It is back, and the person is sure that nothing was saved without it: nothing
  is lost. Open the RAID1 as before, see "Opening both disks". Done.
- It is back, but something was saved while it was away, or the person is not
  sure: go to "The old disk came back".
- It stays away: go on. From now on the old disk must not be plugged in again.
- It is there, but reports errors when it is read: it counts as lost. Close
  everything with `lim --type umount`, unplug it, and do not plug it in again. Go
  on.

## 3. Copy first

Before anything changes the last disk, make a copy of it. The person needs
another disk with as much free space as this one is large. First close the
disk, because a computer that opens the RAID1 at every start may still use it:

```text
lim --type umount
lim --type backup
```

lim asks for the name of the image file. The person types the whole path on the
other disk, such as `/run/media/anna/big/raid-copy`; a name alone lands in the
folder the terminal is in. The copy stays encrypted and opens with the same
passphrase. A disk made from it is a twin: never plug it in beside the original.

- No space for a copy: say that every further step works on the only copy and
  that buying or borrowing a disk first is the safe way. Go on without a copy
  only when the person says so in words.
- The copy breaks off: read the message first. When it names the space or the
  size of the file, the other disk is the reason: a stick that is formatted as
  FAT32 takes no file above 4 GB. When it names an error while reading, stop:
  this disk is failing too. Open it as in step 4 and copy the most important
  files first.

## 4. Reach the data

```text
lim --type mount
```

The person chooses the disk that is left. lim stops and prints a command that
begins with `mount -o degraded`; degraded means "with one disk missing". Hand
over exactly that command, as root. Then the person looks into the folder at
its end: are the files there? Do not go on before they said yes.

## 5. Put in the new disk

It must be at least as large as the old one, and everything on it is erased.
Run the `lim-select-device` skill for the new disk, so that its name replaces
`/dev/sdX`. The commands below do not check whether it is the right disk, so an
error erases the last copy. Right before the first one, look at
`lsblk -o NAME,SIZE,MODEL,FSTYPE` once more: size and model are those of the
new disk, and nothing on it is needed.

`<folder>` is the folder from step 4. As root, one after the other, and stop at
the first error:

```bash
cryptsetup luksFormat /dev/sdX
cryptsetup open /dev/sdX new
btrfs filesystem show <folder>
btrfs replace start -B <devid> /dev/mapper/new <folder>
btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft <folder>
lim --type raid1-boot
```

1. `luksFormat` erases the new disk and encrypts it. It wants `YES` in capitals
   and a passphrase: the one of the old disk, so that both open with the same.
2. `open` asks for that passphrase.
3. `show` lists the disks with a number, the devid. The missing one is the number
   that is marked as missing or not listed, 1 or 2.
4. `replace` copies the data to the new disk. It can take hours; the computer must
   not go to sleep meanwhile, else it may have to start again.
5. `balance` gives files that were saved meanwhile their second copy.
6. `raid1-boot` opens the RAID1 at every start of this machine. The person
   chooses the disk that was left and the new one. Leave this line out when it
   did not do that before: then `/etc/crypttab`, the list of the disks to open,
   has no line with the UUID, the long number, of the disk that was left. `lsblk
   -o NAME,UUID` shows it on the line of the disk itself, not on the line below
   it. When lim asks whether a disk was the lost disk of this RAID1, the person
   says yes only when that is so.

## 6. Only then clean up

Only when `raid1-boot` ran, and ended without an error. Look into `/etc/fstab`,
the list of the folders, first: when `raid1-boot` added a new line although an
old one of this RAID1 is still there, the person writes the folder of the old
line, its second word, into the new line in the same place and removes the old
line. When it is not clear which line is the old one, change nothing and ask for
help.

The lost disk still has a line in `/etc/crypttab`. First plug in every other
disk that this computer opens at its start, else its line looks like the one of
the lost disk. Then the line to remove is the one whose UUID `lsblk -o
NAME,UUID` does not show. When more than one line fits, or none, change nothing
and ask for help. The person removes that line.

When another line of `/etc/crypttab` names the same key file, that file stays
where it is. Otherwise the person moves it out of `/etc/luks-keys` to a safe
place and deletes it only when all disks have opened again after a restart. Do
none of this earlier: lim looks for the lost disk there.

In every case, close the RAID1 with `lim --type umount` and open it again, see
"Opening both disks". When the files are there, both halves work again. The lost
disk is still encrypted; when it is thrown away, nobody reads it without a key.

## Opening both disks

Run `lim --type mount` for the first disk and then once more for the second one.
Say before: "After the first disk lim ends with an error, '1 of 2 disks', and
names a `mount -o degraded` command. That is expected. Do not run that command
now, go on with the second disk." With it, one half would be written alone.

## The old disk came back

This is only for a disk that was away while files were saved on the other one.
When files were saved on both, go back to step 1.

1. Close everything: `lim --type umount`. Then unplug the disk that came back.
2. Make the copy of step 3 from the disk that stayed.
3. Plug the other one in again and open both, see "Opening both disks".
4. As root, with the folder that lim names:

   ```bash
   btrfs scrub start -B <folder>
   btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft <folder>
   ```

   The first line reads everything and brings the older disk up to date. The
   second one gives the files that were saved meanwhile their second copy.
