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
person's language, ask for one thing at a time and wait for the answer. A
message holds one question mark at most: "Is this the new disk, and is it
empty?" are two questions. Explain a technical word where it first appears.
Every command below is for the person's own terminal, the window for typed
commands; never run one yourself, and never ask for a passphrase, the long
password that opens the disks. "As root" means with the rights of the
administrator: `sudo` stands in front of the command. Say so when you first
write it. It never stands in front of `lim`, which asks for these rights itself.
RAID1 is the name for two disks that hold the same data; say so the first time
you use it. These rules stay in force in every skill you go on to.

The commands come from the README, which stays the place to look them up:
<https://github.com/kevinveenbirkenbach/linux-image-manager#one-disk-of-a-raid1-is-missing>.

## 1. Did the two disks go separate ways?

A disk that is only plugged in takes no part: both must be open. Say that first,
then ask one after the other. "I don't know" counts as yes:

1. "Was the disk that is left ever opened without the other one being open too,
   even if that one was plugged in?"
2. "Was the other disk ever opened without this one being open too, here or on
   another computer?"

When an answer leaves open which of the two disks it was, ask only that and
wait. A person who cannot tell them apart has answered both with yes.

When both answers are yes, stop here: two such halves cannot be joined again,
and trying it can destroy one of them. Do not plug in both together before the
files of both are safe. When the other one seems to be broken, a cable or a port
can be the reason. First close this one with `lim --type umount`, and only when
that ended without an error, unplug it. Then let the person try the other one on
another port with another cable. When it still cannot be read, unplug it for
good, plug the disk that is left in again and go on with step 3 for that one.
Say that the files only the broken one held are out of reach here, that a
company for data rescue may still get them, and that the disk is therefore not
thrown away yet. Otherwise each one can hold files that the other does not have,
so first make the copy of step 3 from each of them, one after the other and each
into a file of its own. Say before the first one that this takes the space of
both disks. Without space for them the same rule counts: only when the person
says so in words. Then open one alone as in step 4 and copy its files to another
place. Wait until the person says that this is done, and ask in the next
message: "Do some of the copied files open there?" Close the disk with `lim
--type umount`, unplug it and do the same with the other one. After a yes for
both halves, compare the sizes: a RAID1 holds only as much as its smaller disk,
and the files of both halves must fit in there together. When they do not, the
person needs two larger disks or leaves files out, and decides that before
anything is erased. Only then is the RAID1 set up again, through the
`lim-setup-device` skill: that erases both disks, so now both may be plugged in.
They are encrypted already, so lim refuses them at first; that skill names the
way on. The new RAID1 is empty: the person copies the files of both halves back.
When both hold a file with the same name, each half gets a folder of its own
there, and the person looks at the two and decides.

When one of the answers is no, the halves still fit together. Say: "Keep it that
way: never open both of them alone." The disk that nobody opened alone is the
older one.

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
other disk, which is the row of folders that leads to the file, such as
`/run/media/anna/big/raid-copy`; a name alone lands in the folder the terminal
is in. The copy stays encrypted and opens with the same passphrase. A disk made
from it is a twin: never plug it in beside the original.

- No space for a copy: say that every further step works on the only copy and
  that buying or borrowing a disk first is the safe way. Go on without a copy
  only when the person says so in words.
- The copy breaks off: read the message first. When it names the space or the
  size of the file, the other disk is the reason: a stick in the old format
  FAT32 takes no file above 4 GB. When it names an error while reading, stop:
  this disk is failing too. Open it as in step 4 and copy the most important
  files first. Step 5 is not for this disk, because it reads all of it for
  hours: the copied files go onto a RAID1 of two good disks, which the
  `lim-setup-device` skill sets up.

## 4. Reach the data

```text
lim --type mount
```

The person chooses the disk that is left. lim stops and prints a command that
begins with `mount -o degraded`; degraded means "with one disk missing". Hand
over exactly that command, as root. Then the person looks into the folder at
its end: are the files there? Do not go on before they said yes.

## 5. Put in the new disk

It must be at least as large as the old one, and everything on it is erased. Run
the `lim-select-device` skill for the new disk. Its fixed name, the path below
`/dev/disk/by-id/`, replaces `/dev/sdX` in both commands: the short name can
belong to another disk after a restart. When that is clear, ask as a question of
its own whether something on this disk is still needed. After a yes or an "I
don't know" stop: take another disk, or copy its files to another place first
and go on when they open there. The commands below do not check whether it is
the right disk, so an error erases the last copy. Right before the first one,
look at `lsblk -o NAME,SIZE,MODEL,FSTYPE` once more: size and model are those of
the new disk.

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
6. `raid1-boot` opens the RAID1 at every start of this machine. This line goes
   without `sudo`. The person chooses the disk that was left and the new one.
   Leave this line out when it did not do that before: then `/etc/crypttab`, the
   list of the disks to open, has no line with the UUID, the long number, of the
   disk that was left. `lsblk -o NAME,UUID` shows it on the line of the disk
   itself, not on the line below it. When lim asks whether a disk was the lost
   disk of this RAID1, the person says yes only when that is so.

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

This is only for a disk that was away, which means unplugged or plugged in but
not open, while files were saved on the other one.
When both were opened alone, go back to step 1.

1. Close everything: `lim --type umount`. Then unplug the older disk, the one
   that nobody opened alone. When nobody opened either of them alone, it is the
   one that was away, because nothing could be saved on it meanwhile. When the
   person cannot say which one that was, change nothing: make the copy of step 3
   from both and ask for help.
2. Make the copy of step 3 from the disk that stays, which has the new files.
3. Plug the older one in again and open both, see "Opening both disks".
4. As root, with the folder that lim names:

   ```bash
   btrfs scrub start -B <folder>
   btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft <folder>
   ```

   The first line reads everything and brings the older disk up to date. The
   second one gives the files that were saved meanwhile their second copy.
