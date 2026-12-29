# 009 - Storage that survives

## User Story

As the owner of an encrypted data disk made with lim, I want the disk to
survive a changed device name, a missing disk, a cancelled run and a second
run of the same command, so that a cable in another port, a dead RAID1 member
or a `Ctrl + C` costs me neither my data nor the next start of my machine.

## Defects (reproduced on 2026-12-23 with the code before this requirement)

| Defect | Seen as |
| ------ | ------- |
| Mapper, folder and key file are named after `sda` or `sdb` | a second disk under the same device name overwrites the key file of the first, even when its own registration then fails |
| The fstab line has no `nofail` | with the disk missing the start waits 90 seconds and ends in emergency mode |
| Only the first disk of a RAID1 has an fstab line | first disk missing: emergency mode after 90 seconds; second disk missing: the start waits without a limit and never ends |
| `mount` expects a folder only the set-up makes | it fails and leaves the mapping open, so the next try fails too |
| `single-boot` closes a mapping that is in use | on a mounted disk it says "Device isn't open" and leaves a key slot and a key file |
| `single-boot` with a wrong passphrase | leaves the key file |
| `single-boot` runs a second time | adds a third key slot and overwrites the key file; the slot of the old key stays |
| `backup` checks nothing | overwrites an existing image, reads a mounted disk, leaves half an image under its final name when the folder is full |
| There is no `restore` | a backup can only be written back by hand with `dd` |

Not a defect: disks that swap their device names between two starts. crypttab
names them by UUID, so the start finds them; only lim's own commands used the
wrong names afterwards.

## Decisions (operator-confirmed with the commit of this file; do not re-litigate)

1. **Names from the disk**: the mapper, the mount folder, the
   key file and the crypttab line of a disk are named
   `encrypteddrive-<LUKS UUID>`. The UUID is on the disk, readable without the
   passphrase and the same in every port. Rejected: the kernel name (`sda`),
   today's name, because a second disk in the same port overwrites the key
   file of the first; the `/dev/disk/by-id/` name, because a USB case or
   another controller changes it and some disks have none; a LUKS label,
   because existing disks carry none and writing one changes their header; a
   name the user types, because it needs a question and a check for doubles.
   The header of a foreign disk can hold any text there, so lim takes only a
   well-formed UUID.
2. **A RAID1 is named after its file system**: the mount folder
   and the fstab line of a RAID1 use the btrfs UUID, which both disks share.
   Rejected: the first disk's mapper, today's way, because the volume then
   depends on exactly the disk that may be the dead one; one fstab line per
   disk, because both would mount the same volume on two folders.
3. **Existing installations keep their names**: a disk with a
   crypttab line keeps the name of that line, and its fstab line keeps its
   folder. Running `single-boot` or `raid1-boot` again adds only the missing
   options to every line of these disks and prints each changed line before
   and after. A line of another disk that would still stop the start is named,
   not changed: only the user knows whether that disk is gone. One exception
   (added 2026-12-24): an older lim named a RAID1 after its first disk. When
   that disk was replaced, `raid1-boot` names it with its UUID and asks whether
   it was the lost one. After a yes its fstab line gets the UUID of the file
   system and keeps its folder. After a no it stays, and the RAID1 gets a folder
   of its own. A crypttab line
   lim cannot use stops it: one without a key file, with the key file of
   another disk, with another spelling of the disk than `UUID=`, or a second
   line for the same disk. lim prints the line and what to change, so that the
   name and the fstab line behind it stay. Only where an older lim gave two
   disks one name, the chosen disk loses its line and gets a new name. A line
   whose options take the key from elsewhere, such as a TPM, stays as it is,
   and lim says which option its owner adds. A line with `swap`, `tmp` or
   `plain` is never taken for the chosen disk, also not beside the right line.
   lim never claims that a line with a kernel name is about the chosen disk,
   because another disk may have had that name. Every other byte of both tables stays, whatever their encoding and line ends.
   Rejected: removing such a line, because its fstab line then waits at every
   start for a name nobody makes; renaming on the first run, because paths in
   other programs then point to nothing; a migration command, because nothing
   has to migrate.
4. **A key file is never overwritten**: a key file that does not open its
   disk stops lim, which names the `mv --backup=numbered` command that moves
   it away. Whether it goes is the user's own word. Rejected: a yes/no
   question, because `--auto-confirm` and a quick `y` lose the only key of
   another disk.
5. **A missing disk does not stop the boot**: the crypttab line gets `nofail`,
   the fstab line gets
   `nofail,x-systemd.before=local-fs.target,x-systemd.device-timeout=90s`.
   `nofail` alone drops the order, so services start before the disk is
   mounted and write into the empty folder. An `x-systemd.before=` the user
   wrote stays and does not replace this one. Rejected: `noauto` with an
   automount, because the first access then hangs instead of the boot; a
   shorter limit, because a spinning disk behind USB and the key derivation
   need their time.
6. **A RAID1 with one disk is not mounted by itself**: the boot
   goes on without the volume. `lim --type mount` then prints one line with
   the command that helps, `mount -o degraded <mapper> <folder>`. Rejected:
   `degraded` in fstab, because a disk that only starts late then loses its
   mirror unnoticed, and two disks that were each mounted alone can never be
   joined again; a lim flag that mounts degraded, because the command is one
   line and belongs into the hands of somebody who read it.
7. **`mount` needs no set-up on this machine**: it makes the
   mount folder when it is missing, leaves a mounted disk as it is, and names
   the folder. A registered disk is mounted with the options of its fstab
   line, for example `ro` or `subvol=`, every other disk with `nosuid,nodev`,
   as desktops do, because a disk from another machine must not bring programs
   with the rights of root. A LUKS UUID can be copied too, so the line of a
   registered disk gets `nosuid,nodev` added unless the key file in crypttab
   opens the disk, for a RAID1 both disks. When one disk of a RAID1 is missing,
   lim tests the other one alone, because only that one is mounted by the
   command with `degraded` it prints. The fstab line may name the mapper or
   the UUID of the file system, also quoted or as a link below `/dev/disk`. It
   counts only when it names the mapper of the chosen disk or crypttab knows
   that disk, and for a RAID1 only when crypttab knows the other disk too,
   because a foreign disk can carry the same UUID; otherwise lim says so and uses
   the folder
   named after the mapper of the disk, also for a RAID1, whose usual folder a
   foreign one can share. When that folder stands in fstab too, lim mounts
   nothing. crypttab knows a disk by `UUID=`, `PARTUUID=` or a link below
   `by-uuid`, `by-partuuid` or `by-id` in `/dev/disk`. A line with another link,
   with a kernel name or with `swap`, `tmp` or `plain` proves nothing: the disk
   gets a name of its own, and lim does not look for the mapper of that line in
   fstab. A line by label is neither used nor changed, because several disks
   often share a label and a closed one does not show it: `mount` names the
   line, and the registration stops with what to write there. A mount belongs to
   a disk when it comes from its mapping and has the type of its file
   system, because any user can give another mount that name; the UUID of the
   file system proves nothing, because a copy has it too. Which disks a mounted
   btrfs has, lim asks the kernel (`/sys/fs/btrfs`): `btrfs filesystem show`
   lists a disk that was made with the same UUID beside the original. Rejected:
   refusing and naming `mkdir`, because a disk moved to a second machine is the
   normal case.
8. **Undo, last step first**: `single`, `raid1`, `mount`, `single-boot`,
   `raid1-boot`, `backup` and `restore` register how each step that changes
   something is taken back, before it starts or in one piece with it. An error,
   `Ctrl + C`, `SIGTERM` or a closed terminal runs them in reverse. lim then
   says "Everything this run changed is undone" or names each thing that is left
   with the command that removes it. The first signal counts, every further one
   is ignored, and the undo starts only when the stopped command has ended,
   because the kernel may still finish its mount. The undo touches only what
   this run made: a key slot only with the key lim made, whatever the key file
   holds by then (`cryptsetup` gets that key from memory, not from the file),
   and only on the disk with the LUKS UUID it was added to, a
   file only while it is still the one lim wrote, and never a key file
   that a crypttab line written in the meantime names. Only one command for
   data disks runs at a time, or the undo of one would remove what the other
   made.
   Rejected: a journal on disk that a later run resumes, because it is a second
   truth next to crypttab, fstab and the key slots, and the second run already
   sees those three.
9. **What undo cannot do is said, not hidden**: an erased disk
   does not get its old content back; lim says so. `SIGKILL`, `Ctrl + \` and a
   power cut run no undo; the next run then refuses with the state it found,
   for example a key file that opens nothing. Rejected: keeping a copy of the
   first mebibyte for a roll-back, because it promises a disk that is only half
   there.
10. **A second run changes nothing**: `single-boot`,
    `raid1-boot`, `mount` and `umount` compare first and write only what is
    missing. `single` and `raid1` refuse a disk that already holds a LUKS
    volume and name the `wipefs` command that gives it up. Rejected: relying
    on the typed name alone, because the user typing the same command twice
    types the same name twice.
11. **Registering a disk leaves it as it was**: `single-boot`
    and `raid1-boot` use an open mapping when there is one and close only what
    they opened. Both check that the chosen disks are the whole volume.
    Rejected: closing first, today's way, because it fails on a mounted disk
    after the key slot was added.
12. **A backup is whole or not there**: lim refuses an image
    that exists, a folder with too little space and a device in use; it writes
    `<name>.img.part` and gives it the final name after the size was compared.
    The copy goes into the file lim opened, not to its name, so nobody who owns
    the folder can put a link in its place. The final name is a second link to
    that open file, which never replaces another one. On a file system without
    such links lim renames the `.img.part` without replacing. Either way it then
    checks that the final name leads to the file it wrote.
    Rejected: asking before overwriting, because the old backup is the only
    good one until the new one is complete; compressing, because the free
    space is then a guess; a snapshot of a mounted disk, because dd reads
    below the file system.
13. **`restore` is a command of its own**: it refuses an image
    larger than the device, names how many bytes behind a smaller image keep
    their old content, prints the plan of requirement 005 with "the device is
    overwritten with" and the name of the image, and asks for the typed device
    name. While it writes, lim holds the device exclusively, so no other program
    can mount a part of it. The image stays open from its check to the end of the
    copy; when its size or time changed, lim reports no success. When Linux keeps the old
    partitions of the disk, lim says so. Rejected: a mode of `image`, because that asks for a distribution, users and a
    hostname; a `dd` line in the README, because it has no plan and no check of
    the plugged-in disk.
14. **Out of scope**: the boot side of an image, Tang, remote unlock, other
    file systems, a graphical tool.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["🔎 Reproduce each point on loop devices and at a real boot"] --> P2["📋 Write requirement 009"]
        P2 --> P3{"✅ Owner approves?"}
        P3 -- "✏️ corrections" --> P2
    end
    P3 -- "🤖 yes" --> A1
    subgraph A["🏷️ A · Names from the disk"]
        A1["🔑 Create key files only when they are new, sync them first"] --> A2["🏷️ Name by crypttab line, else LUKS UUID, RAID1 by btrfs UUID"]
        A2 --> AT{"🧪 Swapped names and older installation green?"}
        AT -- "🔴 no: fix" --> A1
    end
    AT -- "🟢 yes" --> B1
    subgraph B["🥾 B · Boot without a disk"]
        B1["📝 Write crypttab and fstab in one step, add the options"] --> B2["🪞 Name the degraded mount for a RAID1 with one disk"]
        B2 --> BT{"🧪 Generators and boots with a missing disk green?"}
        BT -- "🔴 no: fix" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["↩️ C · Cancelled and second run"]
        C1["↩️ Register the undo of each step before the step"] --> C2["🔁 Compare first, write only what is missing"]
        C2 --> CT{"🧪 Stopped at every step and run twice: green?"}
        CT -- "🔴 no: fix" --> C1
    end
    CT -- "🟢 yes" --> D1
    subgraph D["💾 D · Backup and restore"]
        D1["💾 Refuse, copy to .part, compare, rename"] --> D2["⏪ restore through the plan with the typed name"]
        D2 --> DT{"🧪 Checksum after the round trip equal?"}
        DT -- "🔴 no: fix" --> D1
    end
    DT -- "🟢 yes" --> E1
    subgraph E["🤝 E · Hand-over"]
        E1["🧨 Take each fix out once: its test fails"] --> E2["📚 README: names, missing RAID1 disk, restore"]
        E2 --> EF{"💬 Owner feedback?"}
        EF -- "✏️ changes" --> E1
    end
    EF -- "👍 fits" --> F["🏁 Review, hand-over"]
```

## Acceptance Criteria

### Names

- [x] After `lim --type single-boot` of two disks, which then swap their
  device names, each key file still opens its own disk, and
  `lim --type mount` shows the files of each disk under the folder it had
  before.
- [x] Registering a second disk that has the device name of the first leaves
  the key file of the first byte for byte as it was, and no name occurs twice
  in `/etc/crypttab`.
- [x] A disk an older lim registered as `encrypteddrive-sda` keeps the mapper
  name, the folder, the key file and the number of key slots when
  `lim --type single-boot` runs again; only the options are added, and lim
  prints both lines before and after.
- [x] A crypttab line with the UUID of another disk is left alone, also while a
  link of that disk in `/dev/disk/by-uuid` still points to the new disk.
- [x] Two disks an older lim gave the same name are refused with the crypttab
  line to remove; `/etc/crypttab` stays unchanged.
- [x] A disk registered by hand without a key file, with the key file of
  another disk, twice, or as `PARTUUID=`, `/dev/…` or `UUID="…"` is refused with
  what to change; after that change `lim --type single-boot` keeps its name and
  its folder, and no fstab line without `nofail` is left.
- [x] A line with `swap`, `tmp` or `plain` that names the chosen disk is
  refused, alone and beside the right line, and the message does not offer the
  UUID of that disk for it.
- [x] A line whose key comes from a chip, from a part of a file or from a file
  that is erased after the start is left as it is, and lim names the option.
- [x] A disk that holds a volume group instead of a file system is not
  registered, and `lim --type umount` still closes it.
- [x] A copy of an open disk (same LUKS UUID) is refused with a message that
  calls it a copy, also when a desktop opened the original under a name of its
  own; a name that is still open for another disk or for one that was pulled
  out is refused with the command that closes it.
- [x] `lim --type umount` leaves the mount of another device alone whose file
  system has the same UUID, also when that disk was made with this UUID or
  claims to be the second disk of a RAID1. Where btrfs tells the two apart,
  `mount` and the registration refuse such a disk and name the way out.
- [x] A mount that another user made under the name of the disk is neither
  unmounted nor named as the folder of the disk.
- [x] A disk crypttab does not know is never mounted on the folder of an fstab
  line that names the UUID of its file system or another disk, neither alone nor
  as part of a RAID1, whichever of its disks is chosen; lim warns and uses a
  folder of its own with `nosuid,nodev`, or mounts nothing when that folder
  belongs to such a line.
- [x] A disk with the LUKS UUID of a registered one that the key file in crypttab
  does not open is mounted with `nosuid,nodev`, whatever its line says; the
  registered disk keeps the options of its line.
- [x] A disk without encryption is never taken for the second disk of an
  encrypted RAID1.
- [x] A btrfs label that imitates the disk list of `btrfs filesystem show`
  brings no other disk into `mount` or `umount`.
- [x] A LUKS header whose UUID field holds a path or a shell command is
  refused before a name is made of it.

### Missing disk

- [x] With a registered single disk missing, the machine reaches
  `multi-user.target`, and `systemctl is-system-running` does not report
  `maintenance` (`test_the_machine_starts_without_a_registered_disk[single-raid1]`).
- [x] The same holds for a RAID1 when the first and when the second of its
  disks is missing (`test_the_machine_starts_without_a_registered_disk[first-single]`,
  `[second-single]`).
- [x] With all disks present, every data disk is mounted before
  `local-fs.target` is reached
  (`test_every_disk_is_mounted_before_the_local_file_systems_are_reached`).
- [x] `lim --type mount` on the disk that is left prints exactly one line
  about the RAID1; the `mount -o degraded` command in it, run as printed,
  shows the files.
- [x] After the disk that was missing came back and `btrfs scrub` ran, a second
  scrub finds no error and the files written in between can be read.
- [x] After `btrfs replace` onto a new disk, `lim --type raid1-boot` keeps the
  mount folder and leaves one btrfs line for it in `/etc/fstab`.

### Cancelled and second run

- [x] `single-boot`, `raid1-boot` and `mount`, cancelled after each command
  they run and failed instead of each command they run, leave
  `/etc/crypttab`, `/etc/fstab`, `/etc/luks-keys`, the key slots, the open
  mappings, the mounts and the folders as they were.
- [x] `SIGINT`, `SIGTERM` and `SIGHUP` during `cryptsetup luksAddKey` leave
  the same state.
- [x] `single` and `raid1`, stopped at each step until the file system is
  made, leave no mapping, no mount and no LUKS header after the commands they
  printed were run, say so when the old content of the disk is gone, and run
  again without a further step.
- [x] Stopped after that, they name `lim --type mount`, which mounts the new
  volume with mode 0700 for the user.
- [x] `lim --type single-boot | tee log`, stopped with `Ctrl + C`, is undone
  although `tee` ends first; what lim says then goes to the error output.
- [x] Two signals at once, and a signal right after an error, do not stop the
  undo.
- [x] A second lim that starts while one of these commands runs is refused and
  changes nothing.
- [x] `raid1` refuses a disk together with a partition of the same disk, and
  `raid1-boot` a disk together with the partition that holds its volume.
- [x] A disk swapped in while `cryptsetup` asks for the passphrase is not
  wiped by the undo, and one swapped in before the undo of `single-boot` keeps
  its key slots.
- [x] A key file that a new crypttab line names is still there after the undo,
  and lim names it.
- [x] An older key file that somebody puts back while `cryptsetup` asks keeps its
  slot and gets no second one; the registration fails and leaves the slots as
  they were. When the new key file is removed after its slot was added, the undo
  still removes the slot.
- [x] A dangling link at `/etc/crypttab` or `/etc/fstab` is still there after
  the undo, and the file lim made behind it is gone.
- [x] A second `single-boot`, a second `raid1-boot` (also with the disks named
  in the other order), a second `mount` and a second `umount` change nothing.
- [x] `lim --type mount` of a disk whose fstab line says `ro` mounts it read
  only on the folder of that line, whether the line names the mapper, `UUID=`,
  a link below `/dev/disk` or a quoted name, and whether crypttab names the disk
  as `UUID=`, `PARTUUID=` or a link below `by-uuid`, `by-partuuid` or `by-id`. A
  line with its mapper goes before one that a copy shares, and in crypttab the
  `UUID=` of the disk before a `PARTUUID=` that two disks share
  (`test_mount_of_a_disk_whose_line_says_ro_mounts_it_read_only`,
  `test_the_line_with_the_name_of_the_disk_goes_before_one_its_copy_shares`,
  `test_the_uuid_of_the_disk_goes_before_a_partition_uuid_two_disks_share`).
- [x] An fstab line with the label of the chosen disk is neither used by `mount`
  nor changed by `single-boot`; both print the line and the `UUID=` to write.
  After that change the line is kept and used. A disk with a line of its own is
  registered beside such a line.
- [x] `single-boot` on a mounted disk exits 0, and a file open on that disk is
  still writable.
- [x] `single` and `raid1` refuse a disk that holds a LUKS volume, and its
  checksum stays the same.
- [x] `single-boot` refuses one half of a RAID1, and `raid1-boot` refuses two
  single disks; both leave the state as it was.

### Backup and restore

- [x] `lim --type backup` refuses an existing image, an unfinished
  `.img.part`, a missing folder, a folder with too little free space and a
  mounted disk; no file appears or changes.
- [x] A backup stopped at any step before the image has its name leaves neither
  an image nor a `.img.part`; stopped after that, the complete image stays
  (`test_a_backup_stopped_at_any_step_leaves_no_image_and_no_part`).
- [x] An image that another program makes while the copy runs stays byte for
  byte as it is, and a file that another program puts in the place of the
  `.img.part` neither gets the name of the backup nor is removed. Both hold on a
  file system without hard links too
  (`test_a_file_another_program_puts_there_meanwhile_stays`).
- [x] After backup, changed files and `lim --type restore`, the checksum of
  the device equals the checksum of the image, and the files of the day of the
  backup can be read.
- [x] `lim --type restore` prints the plan and asks for the typed device name;
  a wrong name, an image larger than the device and a mounted device leave the
  device unchanged.
- [x] A restore stopped while it writes says that the disk may hold only a part
  of the backup and names the command to run again; so does a restore whose
  image was changed while it ran.
- [x] An image changed between its check and the first write leaves the device
  unchanged; when another file takes its name there, lim writes the image it
  checked.
- [x] While `lim --type restore` writes, mounting a partition of the device
  fails; after the command it works again.
- [x] A restore after which Linux keeps the old partitions says so.

### Tests

- Unit
  - [x] `tests/unit/storage/` covers names, tables, undo, registration, backup
    and restore, `tests/unit/test_luks.py` the key files; they run without root
    and touch no file below `/etc`.
- Integration
  - [ ] n/a: the parts between unit and loop device are cryptsetup, btrfs and
    systemd themselves, and only the root tests have them.
- E2E
  - [x] `make test-e2e-root` runs `tests/e2e/storage/` on loop devices:
    swapped names, missing disk, a run stopped at every step, two runs in a
    row, backup and restore compared by checksum.
  - [ ] Each of these tests fails when its fix is taken out.
  - [x] `make test-qemu-missing-disk` does the real starts with a missing disk
    in a QEMU guest, because the runner cannot restart; `test_missing_e2e.py`
    runs systemd's own generators on the lines lim wrote and checks the units
    they make.
