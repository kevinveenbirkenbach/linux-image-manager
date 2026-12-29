# 001 - Offline boot update of an encrypted lim image

## User Story

As the owner of a Raspberry Pi whose root lim encrypted, I want to plug its SD
card or disk into my computer and run `lim --type boot-update`, so that its
boot side (initramfs, dropbear, Tor remote unlock and unlock keys) matches the
current lim without reflashing and without losing data.

## Decisions (operator-confirmed 2026-12-08; do not re-litigate)

1. **Offline first**: the update works on a device plugged into the host: lim
   opens the LUKS root, mounts boot and root, chroots and rebuilds. The same
   update over SSH or Tor on the running Pi is requirement 002.
2. **New command `boot-update`**: a command of its own in `lim/cli.py`, not a
   mode of `image` or `guided`. Rejected: `lim image` without the transfer
   step, because it asks for user, password and hostname again and mixes setup
   with update.
3. **Scope, all four**: refresh the Tor unlock files and the initramfs; add
   Tor unlock to an encrypted image built without it; replace or add the SSH
   keys dropbear accepts at boot; rotate the onion address and the dropbear
   host keys on purpose.
4. **Identity is kept by default**: the onion key in `etc/tor/initramfs-onion`
   and the dropbear host keys stay unless the operator passes
   `--rotate-onion` or `--rotate-host-keys`. A rotation re-pins the host keys in
   `~/.config/lim/known_hosts` and rewrites the unlock record in
   `~/.config/lim/unlocks/<name>.json`.
5. **`--check` dry run**: lists every file whose installed content differs
   from lim's current one and writes nothing. Rejected: shipping lim's unlock
   files as a distribution package (`lim-unlock` .deb or PKGBUILD), more work
   for the same effect today; may follow later.
6. **Backup before writing**: the initramfs and boot files about to change are
   copied to the host before the first write, and a failed rebuild restores
   them.
7. **Backend from the image**: initramfs-tools or mkinitcpio is detected from
   the mounted root (`etc/initramfs-tools`, `etc/mkinitcpio.conf`), not asked.
8. **Image architecture preflight**: the update calls the architecture-aware
   `crossarch.ensure_ready` before the chroot, with the architecture read
   from the image.
9. **Idempotent**: a second run on an updated image changes no file;
   crypttab, fstab and the bootloader command line never get a duplicate
   entry.
10. **Explicit cutover for shared host keys** (operator-confirmed
    2026-12-15): where the initramfs dropbear uses the system's OpenSSH host
    keys (mkinitcpio), `--rotate-host-keys` alone is refused before any
    change, because it also replaces the keys sshd presents on the running
    system. `--rotate-system-host-keys` together with `--rotate-host-keys`
    rotates both on purpose.
11. **No guessed unlock record** (operator-confirmed 2026-12-15, the new
    record by name 2026-12-22): the record to update is the one bound to the
    disk's LUKS UUID, else the one named after the image hostname. When
    several records are bound to the disk, the hostname record belongs to
    another disk, or no record fits while others exist, boot-update stops
    before any change and lists the candidate records. `--unlock-target NAME`
    picks one; it must exist and is still checked against the disk's LUKS
    UUID. Only the image's own hostname may name a record that does not exist
    yet, and only while no record is bound to the disk: a run that saves its
    result then creates it, so somebody with several devices can repair a
    record that was never saved.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Write requirement 001"] --> P2{"✅ Operator approves?"}
        P2 -- "✏️ corrections" --> P1
    end
    P2 -- "🤖 yes" --> A1
    subgraph A["🔓 A · Open the image"]
        A1["💽 Select device, refuse mounted ones"]
        A2["🔑 Open LUKS root, mount boot + root"]
        A1 --> A2
        A2 --> A3["🔎 Detect backend and image architecture"]
        A3 --> A4["🧬 Architecture preflight"]
        A4 --> AT{"🧪 Unit tests green?"}
        AT -- "🔴 no: fix" --> A1
    end
    AT -- "🟢 yes" --> B1
    subgraph B["📝 B · Plan the update"]
        B1["📋 Diff installed vs lim's unlock files"] --> B2{"🔍 --check?"}
        B2 -- "📄 yes" --> B3["🖨️ Print the diff, write nothing"]
        B2 -- "✍️ no" --> B4["🗄️ Back up initramfs and boot files"]
        B4 --> BT{"🧪 Unit tests green?"}
        BT -- "🔴 no: fix" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["🛠️ C · Apply"]
        C1["🧅 Install or refresh Tor unlock, keep onion key"]
        C2["🗝️ Replace or add dropbear authorized keys"]
        C4["🆕 New onion/host keys, re-pin, rewrite record"]
        C1 --> C2
        C2 --> C3{"🔄 Rotation requested?"}
        C3 -- "🔁 yes" --> C4
        C3 -- "➖ no" --> C5
        C4 --> C5["🏗️ Rebuild initramfs, check bootloader"]
        C5 --> C6{"✅ Rebuild ok?"}
        C6 -- "❌ no" --> C7["♻️ Restore the backup"]
        C6 -- "✔️ yes" --> CT{"🧪 Integration tests green?"}
        CT -- "🔴 no: fix" --> C1
    end
    CT -- "🟢 yes" --> E1
    subgraph E["🚀 E · End to end"]
        E1["🖥️ QEMU: old image, boot-update, boot, Tor unlock"]
        E1 --> ET{"🧪 E2E green in CI?"}
        ET -- "🔴 no: fix" --> C1
        ET -- "🟢 yes" --> EF{"💬 Operator feedback?"}
        EF -- "✏️ changes" --> C1
    end
    EF -- "👍 fits" --> D1["🏁 Review, commit with operator OK, hand-over"]
    C7 --> D2["🛑 Abort with the restore report"]
```

## Acceptance Criteria

### Command

- [x] `lim --type boot-update --help` lists `--check`, `--add-tor-unlock`,
  `--authorized-key PATH` (repeatable), `--replace-authorized-keys`,
  `--rotate-onion`, `--rotate-host-keys`, `--rotate-system-host-keys` and
  `--unlock-target NAME`.
- [x] `lim --type boot-update` run as non-root re-executes itself through
  `sudo` before it selects a device; a direct library call of the update
  without root exits non-zero with "must be executed as root" and touches no
  device.
- [x] `lim --type boot-update` on a mounted device exits non-zero naming the
  device and the `umount` command, before any LUKS prompt.
- [x] `lim --type boot-update` on a device whose root is not LUKS exits non-zero
  with "not a lim-encrypted image" and writes nothing.

### Detection and preflight

- [x] On an image with `etc/initramfs-tools` the initramfs-tools backend is
  used; with `etc/mkinitcpio.conf` the mkinitcpio backend; with neither the
  command exits non-zero naming both paths.
- [x] The image architecture is read from the image (ELF header of
  `usr/bin/env` in the root) and passed to `crossarch.ensure_ready`; an armv7l
  host without a `qemu-aarch64` handler and an aarch64 image exits before the
  backup step.

### Check mode

- [x] `lim --type boot-update --check` prints one line per differing file (hook,
  premount, bottom, torrc, authorized_keys) with `changed`, `missing` or
  `current`, exits 0 when all are current, 1 when one is not and 2 when the
  check itself fails, so a failed check never reads as outdated.
- [x] After `--check` the sha256 of every file on the boot and root
  partitions is unchanged.

### Backup and restore

- [x] Before the first write, the current initramfs and every file the run
  will change are copied to
  `~/.local/share/lim/boot-backups/<name>/<timestamp>/` on the host, mode 0700.
  The copy holds the private keys of the old boot side, so lim says that it
  can be deleted once the device has booted.
- [x] When the initramfs rebuild exits non-zero, the backed-up files are
  restored and their sha256 equals the backup's; the command exits non-zero
  naming the backup directory. While lim copies a file, only root can read
  the copy.
- [x] A rebuild that exits 0 but does not write an existing initramfs, for
  example with `update_initramfs=no`, fails and restores the backup in the
  same way; so does one after which no initramfs lies on the boot partition.
  On a running system, lim refuses before any change when `/etc/fstab` names
  a partition at `/boot` or `/boot/firmware` and nothing is mounted there.
- [x] `boot-update` has an offline check: with the disk plugged in here, nothing
  starts from the new initramfs, so lim lists every one it built and looks for
  dropbear, the authorized keys, on Debian the entry of the encrypted root, and
  for Tor and its onion key when the disk has Tor unlock. When one of them is
  missing, lim restores the backup in the same way and names what is missing
  (`test_missing_initramfs_entry_on_plugged_disk_restores_backup`,
  `test_an_initramfs_of_arch_that_lacks_a_part_restores_the_backup`,
  `test_a_disk_without_tor_needs_no_tor_in_its_initramfs`,
  `test_a_disk_without_tor_still_needs_dropbear`). A run that only removes the
  Tang binding goes on without dropbear when no initramfs held it before, after
  the question of requirement 003, and says that the disk opens only at the device itself
  (`test_a_disk_that_never_had_dropbear_loses_its_tang_binding`).
- [x] Only an initramfs that `--accept-boot-file` names may stay as it was,
  and only in a run that adds no Tor unlock, unlock key or Tang binding and
  rotates nothing: the device would start from the old one. lim warns that it
  holds nothing this run added and still holds what the run removed.
- [x] Ctrl+C, a closed terminal or a termination before the update is
  complete restores the backup in the same way, once the running command has
  ended; a second one stops neither the restore nor the closing of the image.
  A complete update finishes and closes the image despite them.

### Tor unlock

- [x] Without rotation, `etc/tor/initramfs-onion/hostname` has the same
  content before and after the run.
- [x] With `--add-tor-unlock` on an encrypted image without Tor unlock, the
  hook, premount, bottom and torrc files are installed, an onion address is
  generated and printed, and the unlock record is written.
- [x] `--add-tor-unlock` on an image that already has Tor unlock refreshes
  the files and keeps the address.

### Unlock keys

- [x] `--authorized-key PATH` appends the key to dropbear's
  `authorized_keys` once; a second run with the same key leaves the file
  byte-identical.
- [x] `--replace-authorized-keys` with one or more `--authorized-key` leaves
  exactly those keys in dropbear's `authorized_keys`, mode 0600.
- [x] `--replace-authorized-keys` without `--authorized-key` exits non-zero
  and writes nothing.
- [x] A file for `--authorized-key` without a key that dropbear takes for the
  unlock ends the run before lim asks for a disk
  (`test_a_key_that_could_not_unlock_is_refused_before_any_device`).

### Rotation

- [x] `--rotate-onion` produces a new `hostname`, updates `target` in
  `~/.config/lim/unlocks/<name>.json` and prints old and new address.
- [x] `--rotate-host-keys` regenerates the dropbear host keys and replaces
  the alias entry in `~/.config/lim/known_hosts` with the new public keys;
  the old keys are no longer listed.
- [x] On mkinitcpio, `--rotate-host-keys` without `--rotate-system-host-keys`
  exits non-zero naming `--rotate-system-host-keys`, before any backup or
  write; with both flags it rotates and re-pins as above. On
  initramfs-tools, `--rotate-host-keys` alone rotates.
- [x] With several unlock records bound to the disk's LUKS UUID, a rotation
  exits non-zero listing their names and writes no backup and no record;
  `--unlock-target NAME` updates only that record. An unknown NAME, or one
  bound to another disk, exits non-zero before any backup.
- [x] When only records of other devices exist, a recording run with the
  image's own hostname as `--unlock-target` creates its record and leaves the
  others unchanged. It exits non-zero before any backup when a record is
  bound to the disk, the record of that name is unreadable or a saved name
  differs from it only in case, because ssh trusts the pinned keys of both
  for either; the message names that record. An image without Tor unlock has
  no address to record: the run goes on, creates none and says so.
  `--unlock-target` alone never creates one.
- [x] `lim --type guided` asks for another hostname when it differs only in
  case from a saved record's name. A record saved there or by boot-update
  ends the trust in keys that were pinned for an earlier device of that
  name, whatever its case, unless that device still has its own record.
- [x] A record bound to the disk's LUKS UUID is updated even when its name
  differs from the image hostname.
- [x] Without a rotation flag, the dropbear host key files have the same
  sha256 before and after the run.

### Idempotence

- [x] A second `lim --type boot-update` without flags on the just-updated image
  reports every file `current` in its `--check` stage and leaves crypttab,
  fstab and the bootloader command line byte-identical.

### Tests

- Unit
  - [x] Backend detection, architecture detection, the diff of `--check` and
    the authorized_keys merge and replace are covered by tests under
    `tests/unit/image/` that run without root.
  - [x] The restore path is covered by a unit test whose fake rebuild fails
    and which asserts the restored file contents.
- Integration
  - [x] A rootless test builds a fake image tree (boot and root directories,
    no LUKS), runs the update steps against it and asserts the idempotence
    and rotation criteria.
- E2E
  - [x] A QEMU test in CI builds a Debian image with lim's previous Tor
    files, runs `lim --type boot-update`, boots it and unlocks it over the
    Tor test network, with the onion address unchanged.
  - [x] The same QEMU test with `--rotate-onion` unlocks over the new address
    and fails over the old one.
