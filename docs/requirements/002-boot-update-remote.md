# 002 - Remote boot update over SSH or Tor

## User Story

As the owner of a headless Raspberry Pi with a lim-encrypted root, I want to
run `lim --type boot-update --remote <saved name>` from my computer while the
Pi is up, so that its boot side gets the same update as in requirement 001
without taking the SD card out.

## Decisions (operator-confirmed 2026-12-08; do not re-litigate)

1. **Depends on 001**: the remote update applies the same steps, flags and
   defaults as the offline `lim --type boot-update` (identity kept, `--check`,
   backup, idempotence, the four scope items); only the transport differs.
2. **Transport**: SSH to the running system at the address and user the
   operator names (`--address HOST --remote-user USER`), through `torsocks`
   when HOST is an `.onion`, with `StrictHostKeyChecking=yes` against the
   running system's own sshd host keys, pinned as alias `system.<name>`.
   Rejected: copying a prepared initramfs from the host, because the
   target's kernel version and modules decide its content. Changed
   2026-12-18 after review: the saved unlock record's onion address and
   pinned alias belong to the initramfs only (its tor serves that onion,
   and on Debian its dropbear host keys differ from sshd's), so after boot
   nothing answers there with that key. Rejected then: a second onion
   service on the running system, because every Pi would keep a permanent
   onion SSH endpoint; and the same onion in both phases, because it loads
   the unlock onion key into a long-running daemon and one address would
   serve two SSH servers.
3. **Rebuild on the target**: lim copies its unlock files to the target and
   runs `update-initramfs -u` or `mkinitcpio -P` there with sudo.
4. **Lock-out guard**: before the reboot prompt lim checks on the target that
   the new initramfs contains dropbear, the authorized keys and, with Tor
   unlock, tor and the onion key; a failed check restores the backup on the
   target and never offers the reboot.
5. **Reboot is the operator's**: lim prints the unlock command for the next
   boot and asks before rebooting; it never reboots on its own.
6. **System host key pin** (added 2026-12-18): the guided build
   (`lim --type guided`), which saves the unlock record, and every offline
   `lim --type boot-update` that finds the disk's record read the running
   system's sshd public host keys from the image and pin them as
   `system.<name>` next to the initramfs alias; `--unlock-target NAME`
   alone does only that. A remote boot-update of a record without that pin
   refuses before connecting, naming
   `lim --type boot-update --unlock-target NAME`; it never trusts a key on
   first use.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Write requirement 002"] --> P2{"✅ Operator approves, 001 done?"}
        P2 -- "✏️ corrections" --> P1
    end
    P2 -- "🤖 yes" --> A1
    subgraph A["🔌 A · Connect"]
        A1["📇 Pick the saved unlock record"]
        A2["🧅 SSH, torsocks for .onion, pinned host key"]
        A1 --> A2
        A2 --> A3["🔎 Detect backend and kernel on the target"]
        A3 --> AT{"🧪 Unit tests green?"}
        AT -- "🔴 no: fix" --> A1
    end
    AT -- "🟢 yes" --> B1
    subgraph B["🛠️ B · Update on the target"]
        B1["🗄️ Back up initramfs and boot files on the target"]
        B2["📦 Copy lim's unlock files, apply 001's steps"]
        B1 --> B2
        B2 --> B3["🏗️ Rebuild initramfs with sudo"]
        B3 --> B4{"🛡️ New initramfs holds dropbear, keys, tor?"}
        B4 -- "❌ no" --> B5["♻️ Restore backup on the target"]
        B4 -- "✔️ yes" --> BT{"🧪 Integration tests green?"}
        BT -- "🔴 no: fix" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["🚀 C · End to end"]
        C1["🖥️ QEMU: guest, remote update via Tor, reboot, unlock"]
        C1 --> CT{"🧪 E2E green in CI?"}
        CT -- "🔴 no: fix" --> B1
        CT -- "🟢 yes" --> CF{"💬 Operator feedback?"}
        CF -- "✏️ changes" --> B1
    end
    CF -- "👍 fits" --> D1["🏁 Review, commit with operator OK, hand-over"]
    B5 --> D2["🛑 Abort, no reboot offered"]
```

## Acceptance Criteria

### Connection

- [x] `lim --type boot-update --remote NAME --address HOST --remote-user
  USER` reads `~/.config/lim/unlocks/NAME.json`; an unknown NAME exits
  non-zero listing the saved names, and a missing `--address` or
  `--remote-user` exits non-zero naming the flag.
- [x] The SSH argv carries `StrictHostKeyChecking=yes` and
  `HostKeyAlias=system.<NAME>`, and starts with `torsocks` when HOST ends in
  `.onion`; a host key mismatch exits non-zero before any file is copied.
- [x] The guided build and every offline `lim --type boot-update` that
  finds the disk's record pin the image's `/etc/ssh/ssh_host_*_key.pub` as
  `system.<NAME>`; `lim --type boot-update --unlock-target NAME` alone pins
  and changes no boot file; a remote run for a record without that pin
  exits non-zero before connecting, naming that command.

### Update

- [x] Every flag of requirement 001 (`--check`, `--add-tor-unlock`,
  `--authorized-key`, `--replace-authorized-keys`, `--rotate-onion`,
  `--rotate-host-keys`) has the same effect on the target as offline.
- [x] The backup is written on the target under
  `/var/backups/lim/boot/<timestamp>/`, mode 0700, before the first write;
  only packages that the update still needs are installed earlier.
- [x] A connection that breaks before the update is complete, or Ctrl+C,
  restores the backup on the target and gives the package manager's lock
  back. The error tells the operator to run the command again before the
  target reboots, because a complete update may have changed its address or
  keys.
- [x] Once the target has reported a complete update, lim saves the new
  address and keys before it obeys Ctrl+C, a closed terminal or a
  termination, and also when the connection breaks after that report. A
  connection that falls silent ends by itself, so lim never waits for a
  target that is gone.
- [x] The target seals that report (HMAC-SHA256) with a random key that lim
  sent with its upload and that is never printed. lim uses a report only
  when the seal fits its exact text. Any other output of the target, such as
  a message of another account in the middle of the report, changes nothing
  on the operator's machine; lim then says to run the command again.
- [x] After a rotation the target keeps its result in a file that only root can
  read. When the report got lost, the next run of the same command makes no new
  keys as long as the target still has those, and lim saves them.

### Lock-out guard

- [x] After the rebuild, lim lists the new initramfs (`lsinitramfs` or
  `lsinitcpio`) and requires dropbear, `authorized_keys`, with Tor unlock
  `tor` and the onion key, and on Raspberry Pi OS a `cryptroot/crypttab` that
  is not empty; any missing entry restores the backup and exits non-zero
  without the reboot prompt.
- [x] lim never runs `reboot` unless the operator answers `y` to the reboot
  prompt.

### Tests

- Unit
  - [x] The SSH argv construction, the record lookup and the initramfs
    content check are covered under `tests/unit/image/` without network.
- Integration
  - [x] A rootless test runs the remote steps against a local SSH server in a
    container with a fake initramfs listing, covering the restore path.
- E2E
  - [x] A QEMU test in CI boots a lim-encrypted Debian guest, runs
    `lim --type boot-update --remote` over the Tor test network, reboots it and
    unlocks it over the same onion address.
