# 003 - Self-unlock through Clevis and Tang over WireGuard or Tor

## User Story

As the operator of lim-encrypted servers, I want a server that rebooted after
a power cut or a planned update to fetch its unlock key on its own from my Tang
server over WireGuard or Tor, so that it comes back without me typing the
passphrase, while a stolen device still stays locked and tampering that the
check after unlock can see is reported.

## Decisions (operator-confirmed 2026-12-16; do not re-litigate)

1. **Pull, not push**: the server's initramfs fetches the key itself through
   Clevis from a Tang server; no watcher sends a passphrase. Rejected: a
   watcher that pushes the passphrase over `lim --type remote-unlock`, because
   a password then travels the network and the watcher holds it.
2. **Transport is WireGuard or Tor only**: the initramfs reaches Tang only
   through a WireGuard tunnel or a Tor onion service, never over a plain LAN or
   internet route. Rejected: LAN-only Tang, because the server has to unlock
   away from the home network too. Away means at a site other than the
   operator's network where Tang runs; requirement 004 still needs the
   server present on the LAN of its own site after a power cut. Changed
   2026-12-16 after review: after a power cut the initramfs reaches Tang
   through the site probe's relay on the site LAN, not over its own
   WireGuard or Tor transport, because a copied transport key and a decoy
   on the site LAN could otherwise unlock a stolen server elsewhere. The
   WireGuard or Tor transport stays for the planned-reboot window.
3. **The transport keys are no custody proof**: the WireGuard and Tor client
   keys live unencrypted in the initramfs, so Tang answers only inside a
   release window the watcher of requirement 004 opens. This requirement makes
   the server ready for that window; it never relies on the transport alone.
4. **Own keyslot**: Clevis binds a dedicated LUKS keyslot per Tang server; the
   operator's passphrase keyslot stays, and manual unlock with
   `lim --type remote-unlock` keeps working over dropbear.
5. **Tamper check after unlock**: the image records the sha256 of every boot
   file in the encrypted root; a unit compares them after each unlock and
   reports a mismatch to the watcher of requirement 004, which marks the
   server as lost; its next deploy rotates the Tang keys.
   Rejected: checking before the unlock, because a tampered initramfs can lie
   about itself and the Pi has no TPM.
6. **Both backends**: initramfs-tools (Debian, Raspberry Pi OS) and mkinitcpio
   (Arch) get the same feature, through `lim --type image` and through
   `lim --type boot-update` of requirement 001.
7. **One record per package transaction** (added 2026-12-17 after the
   PR 26 review): the pre-transaction hook writes a record of its own per
   transaction, and the post-transaction hook deletes only that record, so a
   later successful transaction never removes the record a failed one left
   behind. Rejected: one append-only record with a block per transaction,
   because every hook would have to lock and rewrite a shared file.
8. **The transport config stays private** (added 2026-12-18 after issue
   #27): the role of requirement 004 writes the exported transport config as
   a root-owned 0600 file and copies it only over SSH; lim refuses a
   `--tang-transport-config` file that group or others can read and deletes
   the file after a successful bind. The same keys sit unencrypted in the
   initramfs (decision 3), so this protects the maintenance host. The backup
   that boot-update keeps there (requirement 001) holds them too, readable by
   root only; lim says that it can be deleted once the device has booted.
   Rejected:
   an age-encrypted export, because it adds a dependency and key handling;
   and stating the limit only.
9. **Only files the system rewrites by design are excluded from the tamper
   check** (added 2026-12-18 after issue #27): lim excludes GRUB's
   `grubenv` and the systemd-boot `loader/random-seed`; the exclusion list
   lives in code with the reason per entry. `config.txt` and
   `cmdline.txt` stay checked: a hand edit is accepted only by
   `lim --type boot-update --accept-boot-file PATH` on the maintenance host,
   and any edit it does not name raises a tamper report on purpose; the
   README says so. FAT metadata is no file and is never hashed. Rejected:
   excluding `config.txt` and `cmdline.txt`, because a tampered kernel
   command line such as `init=/bin/sh` would go unseen; and an allowlist of
   kernel, initramfs, dtb and firmware, because unlisted files such as a new
   bootloader stage would go unchecked.
10. **The Tor initramfs carries the client** (added 2026-12-18 after issue
    #27): with `tor`, the built initramfs contains the Tor client binary and
    the onion client authorization key, checked by its content list.
11. **Hand edits are accepted by name** (added 2026-12-18 after the PR 32
    review): `--accept-boot-file PATH`, repeatable, takes over the hash of
    exactly the named boot files, prints each path with its old and new
    sha256 and records them in the unlock record. It runs only in
    `lim --type boot-update` on the maintenance host, with the device
    unlocked offline, so whoever controls the running server cannot use it.
    Rejected: an interactive yes/no per mismatch, because it cannot run
    unattended and a stray yes adopts a tampered file; and allowing no hand
    edits at all, because it needs a lim flag for every boot setting.
12. **Only the initramfs waits for a failed update** (added 2026-12-18
    after the PR 32 review): while a failed transaction's record is left
    behind, only a mismatch in the initramfs, the one file a package
    transaction regenerates on its own, becomes a failed-update report. A
    mismatch in the kernel command line, `config.txt` or lim's own boot
    config stays a tamper report, also when a firmware package's hook
    rewrote it; only `--accept-boot-file` takes it over.
    Rejected: the same exception for every file no package ships,
    because a direct `init=/bin/sh` edit would then raise no tamper report
    and no key rotation.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Write requirements 003 and 004"] --> P2{"✅ Operator approves?"}
        P2 -- "✏️ corrections" --> P1
    end
    P2 -- "🤖 yes" --> A1
    subgraph A["🔐 A · Initramfs transport"]
        A1["🧩 WireGuard hook for initramfs-tools and mkinitcpio"]
        A2["🧅 Outbound Tor through SOCKS for the Clevis fetch"]
        A1 --> A2
        A2 --> AT{"🧪 Unit tests green?"}
        AT -- "🔴 no: fix" --> A1
    end
    AT -- "🟢 yes" --> B1
    subgraph B["🔑 B · Clevis binding"]
        B1["🗝️ Bind a dedicated keyslot to the Tang URL"]
        B2["🔁 boot-update adds, refreshes or removes the binding"]
        B1 --> B2
        B2 --> BT{"🧪 Integration tests green?"}
        BT -- "🔴 no: fix" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["🛡️ C · Tamper check"]
        C1["📜 Record boot file hashes in the encrypted root"]
        C2["🔎 Compare after unlock, report a mismatch"]
        C1 --> C2
        C2 --> CT{"🧪 Tests green?"}
        CT -- "🔴 no: fix" --> C1
    end
    CT -- "🟢 yes" --> E1
    subgraph E["🚀 E · End to end"]
        E1["🖥️ QEMU: guest unlocks from Tang over WireGuard, then over Tor"]
        E2["🚫 Closed window: guest stays locked"]
        E1 --> E2
        E2 --> ET{"🧪 E2E green in CI?"}
        ET -- "🔴 no: fix" --> A1
        ET -- "🟢 yes" --> EF{"💬 Operator feedback?"}
        EF -- "✏️ changes" --> A1
    end
    EF -- "👍 fits" --> D1["🏁 Review, commit with operator OK, hand-over"]
```

## Acceptance Criteria

### Transport

- [ ] `lim --type image` and `lim --type boot-update` accept
  `--tang-url URL` with `--tang-transport wireguard|tor`; without
  `--tang-transport` lim exits non-zero naming the flag.
- [ ] `--tang-transport-config FILE` takes the transport config that the
  role of requirement 004 exports for this server at deploy: for
  `wireguard` the interface config with private key, peer, endpoint and
  allowed IPs, for `tor` the onion address and the client authorization key;
  for both the relay address of the site probe, the window minutes, the
  grace period and the Clevis retry interval; without it lim exits non-zero
  naming the flag.
- [ ] With `wireguard`, the built initramfs contains the `wireguard` module,
  `wg` and the interface config; the tunnel comes up before the Clevis hook
  runs, checked by the hook order in the built image.
- [ ] With `tor`, the Clevis hook config names the Tang URL only as a target
  of Tor's SOCKS port with `socks5h`, and the built initramfs contains the
  Tor client binary and the onion client authorization key, checked by its
  content list.
- [x] A `--tang-transport-config` file that group or others can read is
  refused before any write: lim exits non-zero naming the file and its mode.
  So is a file that names a JSON key twice. After a successful bind lim
  deletes that file.
- [x] A direct Tang URL outside the allowed IPs of the WireGuard config, or
  for `tor` not the onion address of the Tor config, is refused before any
  write.
- [x] The relay URL of `--tang-relay-url` is checked on its own, never
  against the WireGuard or Tor rule: its host must be a literal IP address
  equal to the site probe's relay address in the transport config. A
  hostname, a URL with user info, or any other address is refused before
  any write, naming the flag and the expected address.

### Binding

- [x] Binding needs no Tang connection: `--tang-adv FILE` takes the
  advertisement that the role of requirement 004 exports for this server at
  deploy, and lim passes it to `clevis luks bind` as `adv`, so binding works
  while the release window is closed; `--tang-url` without `--tang-adv` exits
  non-zero naming the flag.
- [ ] `--tang-relay-url URL` names the site probe's relay on the site LAN.
  The binding is one Clevis `sss` pin with threshold 1 over two Tang pins
  with the same advertisement, the relay URL and the direct URL, so the
  initramfs tries both and whichever path the open window allows answers;
  without `--tang-relay-url` lim exits non-zero naming the flag.
- [ ] The Clevis binding uses its own LUKS keyslot; `cryptsetup luksDump`
  shows the passphrase keyslot unchanged after binding.
- [ ] `lim --type boot-update --remove-tang-unlock` removes the binding and
  every Clevis keyslot bound to that Tang server, a duplicate included, so
  it also clears a duplicate that no current advertisement matches; the
  dropbear unlock still works afterwards. The same run takes the transport
  hooks, the transport config and its keys out of the image and the
  initramfs, so no later boot waits for the tunnel. An initramfs that stays
  because `--accept-boot-file` names it keeps those keys, and lim warns about
  it. The tamper check stays,
  updated to the lim that runs the removal, and its report of a boot without
  the transport names no transport config.
- [ ] When Tang does not answer within the configured timeout, the boot falls
  back to the dropbear prompt; it never hangs.
- [ ] While the dropbear prompt waits, the Clevis fetch retries at a
  configured interval, so a window that opens after the first timeout still
  unlocks the server; the first successful unlock, by Tang or by the
  passphrase, ends both.
- [ ] The retry interval comes from the transport config, never from a lim
  flag, and is shorter than both the window minutes and the grace period of
  the same config, so no window opens and closes between two attempts and a
  lost answer is retried inside the grace period, which requirement 004
  keeps open after a served request even past the window minutes; lim
  refuses a config whose
  interval is longer or equal before any write, naming the retry interval,
  the window minutes and the grace period.

### Tamper check

- [ ] The encrypted root holds `/etc/lim/boot-files.sha256` covering every
  file of the boot partition (kernel, initramfs, boot config, firmware,
  bootloader, device trees), refreshed by every lim boot-update and by a
  package manager hook (APT or pacman) that lim installs into the image and
  that runs after every transaction touching the boot partition, so a
  regular kernel or firmware update raises no tamper report.
- [ ] The check excludes only the files the system rewrites by design,
  `grubenv` of GRUB and `loader/random-seed` of systemd-boot, so a change of
  either raises no tamper report; the exclusion list is in code with a
  reason per entry. The marker file `ssh` stays checked too, but may
  disappear: Raspberry Pi OS deletes it at its first boot. A changed marker
  raises a report, and so does an added one, unless its hash is still stored
  from before that deletion. `config.txt` and `cmdline.txt` stay checked: an
  edit of either raises a tamper report unless `--accept-boot-file` names it,
  and the README says so. FAT metadata is never hashed.
- [ ] `lim --type boot-update --accept-boot-file PATH`, repeatable, takes
  over the hash of exactly the named boot files, prints each path with its
  old and new sha256 and records them in the unlock record that
  boot-update selects by decision 11 of requirement 001 (the disk's LUKS
  UUID, else `--unlock-target NAME`); every other mismatch that the
  refresh rule below does not except still sends its tamper report and
  stops the whole refresh, and a named
  path outside the boot partition is refused before any write, naming the
  path. Every other `--type`, and the remote boot-update of a running
  server (requirement 002), refuses the flag before any write, and
  `lim --type boot-update --help` lists it as repeatable.
- [ ] Every refresh checks before it writes: `lim boot-update` before its
  own changes, and the package manager through a pre-transaction hook before
  the transaction, compare the current hashes with the stored ones. A
  mismatch, other than the partial package change below, the initramfs
  while a failed transaction's record is left behind, or, in
  `lim boot-update` only, a file that `--accept-boot-file` names, sends a
  tamper report and stops the refresh
  from taking over any hash, so an update never turns a tampered file into
  the new baseline. An offline `lim boot-update`, which the server's watcher
  channel does not reach, only prints that report. On a running server
  `lim boot-update` holds the package manager's lock from its check until it
  has taken over the hashes or restored the backup, so no transaction
  compares half-written boot files; packages it still needs are installed
  before that. With no mismatch, the post-transaction hook, or
  `lim boot-update` after its changes, takes over every new hash, kernel,
  initramfs and firmware written by the update included. While a record of
  an earlier failed transaction is left behind, the post-transaction hook
  takes over only the hashes of files that its own transaction's packages
  ship; every other changed file keeps its stored hash, the initramfs until
  `lim boot-update` rebuilds it and takes it over, every other file, the
  kernel command line and lim's boot config included, until
  `--accept-boot-file` names it, so a later
  successful transaction never baselines a change the left-behind record
  cannot explain. This is intended: an initramfs that a later kernel
  update regenerates stays un-baselined and raises the failed-update
  report below at every check until `lim boot-update`.
- [ ] A failed package transaction runs no post-transaction hook, so it can
  leave boot files changed without a new baseline. The pre-transaction hook
  writes a new record of its own under `/etc/lim/pending/` in the encrypted
  root, holding the name, version and archive sha256 of each package the
  transaction installs, and points `/etc/lim/pending/current` at it; the
  package manager's lock allows one transaction at a time. The
  post-transaction hook deletes only the record `current` names, and
  `current` itself, so a record a failed transaction left behind survives
  every later transaction. A check, whether a pre-transaction hook,
  `lim boot-update` or the boot unit, that finds records left behind uses
  each for the files it explains; each record stays until `lim boot-update`
  has taken over every hash it covers, and `lim boot-update` then deletes
  it. It accepts a cached package only when its
  archive sha256 equals the recorded one and the package manager's own
  signature check of the archive passes (its detached `.sig` checked with
  `pacman-key --verify` for pacman, the signed `Release` and `Packages`
  hashes for APT, each `InRelease` checked with the keyrings its source's
  `Signed-By` names, else with `trusted.gpg` and `trusted.gpg.d`). A
  mismatching file equal to that file as shipped in such
  a package is a partial package change: lim logs it, takes over its hash
  and sends no tamper report. The initramfs, which no package ships but a
  package transaction regenerates, cannot be checked that way: while a
  record is left behind, a mismatch in it sends a failed-update report
  through the watcher channel of requirement 004 instead of a tamper
  report, at every check until `lim boot-update`, which rebuilds it, takes
  over its hash. The kernel command line, `config.txt` and lim's own boot
  config get no such exception: a mismatch in them stays a tamper report
  even while a record is left behind, also when a firmware package's hook
  (Debian's `raspi-firmware`) rewrote them, until `--accept-boot-file`
  names them. Any other
  mismatch, and any mismatch when no record exists or the package fails its
  check, stays a tamper report.
- [ ] `lim --type boot-update` with a new `--tang-adv` and
  `--tang-transport-config` for a server that already has a binding
  replaces it: it binds the new Clevis keyslot first, checks it with
  `clevis luks list`, and only then removes the old one, so
  `cryptsetup luksDump` shows exactly one Clevis keyslot per Tang server.
  The files and keys of the old transport leave the image in the same run,
  so after a switch between WireGuard and Tor, or to a new onion address,
  the initramfs starts only the new transport.
  With no free keyslot or a failed bind, lim exits non-zero and leaves the
  old binding in place. An update that fails or is stopped after the bind
  removes the new keyslot again. When the removal of either keyslot fails or
  lim is killed after the bind, two Clevis keyslots exist for one Tang
  server. The next `lim --type boot-update` with `--tang-adv` and
  `--tang-transport-config` keeps the one whose pin carries that
  advertisement and the relay and direct URLs of that config, and removes
  the other; when both carry them, it keeps the lower-numbered keyslot;
  when neither does, lim exits non-zero before any write, naming both
  keyslots.
  A `lim --type boot-update` without `--tang-adv` changes neither and warns,
  naming both, and `--check` reports the duplicate without changing it.
- [x] A unit compares the hashes after each boot and, on a mismatch, logs the
  changed paths and sends a tamper report through the watcher channel of
  requirement 004.
- [ ] An entry of the boot partition that is no readable regular file, or
  whose name holds a control character, counts as a mismatch like any other
  file and never stops the report. So does a folder that lists a name twice,
  and everything beyond 4 GiB of files or 256 KiB of paths. A report that
  would grow too long for the watcher names the first paths and the number
  of the others.
- [ ] lim copies the file given to `--tang-transport-config` into the
  initramfs byte for byte. Before `switch_root` the initramfs writes the
  sha256 of that copy to `/run/lim/transport-config.sha256`, which survives
  into the booted system, and after each boot the same unit reports that
  file's value through the watcher channel of requirement 004, so the role
  learns which config the server booted with, also when a `lim boot-update`
  has since written a newer initramfs that has not booted yet.
- [ ] The README and `lim --help` state the limit of this check: a modified
  initramfs runs before the unit with the unlocked root and can disable the
  unit or its report, so the check catches only tampering that does not also
  target it; while a failed transaction's record is left behind, a changed
  initramfs raises only a failed-update report until `lim boot-update`
  rebuilds it; and a hand edit of a boot file is accepted only through
  `--accept-boot-file`. Protection
  of a stolen device rests on the release window of requirement 004: a
  power-cut window answers only through the relay on the server's site LAN,
  and a planned-reboot window needs the root-only watcher key and lasts only
  its minutes, plus at most one grace period after a served request; until
  the server confirms its latest transport config, requirement 004 raises
  both minutes and grace period to twice the longest retry interval the
  server may still run.

### Tests

- Unit
  - [ ] Hook order, argv of the Clevis bind with the offline advertisement
    as one `sss` pin over the relay and the direct URL and of the unbind,
    the direct and relay Tang URL validation, the retry interval check, the
    hash file writer, the package manager hook files for APT and pacman, the
    refresh that stops on a mismatch found before it writes, the partial
    package change after a failed transaction (record written, kept across
    checks and across a later successful transaction whose post-transaction
    hook deletes only its own record and takes over only the hashes of its
    own packages' files, deleted by `lim boot-update`, a
    generated file reported as a failed update at every check until then,
    a package that fails its sha256 or signature check refused), the
    byte-for-byte copy of the transport config, its sha256 in
    `/run/lim/transport-config.sha256` and the boot unit's report of it,
    and the binding
    replacement that binds before it removes, keeps the old
    binding on a failed bind and cleans up a duplicate keyslot are covered
    under `tests/unit/image/`.
  - [ ] A modified boot file raises a tamper report naming the path; a
    kernel or firmware update run through the pre- and post-transaction hooks
    gives a new baseline and no report; a changed `grubenv` or
    `loader/random-seed` raises no report, while a direct edit of
    `config.txt`, `cmdline.txt` or lim's boot config raises one, also
    while a failed transaction's record is left behind and when a firmware
    package's hook rewrote it; `--accept-boot-file`, given twice, takes over
    only the two named files, prints their old and new sha256 and records
    them in the unlock record, the others keep their tamper report, and a
    named path outside the boot partition, another `--type` or a remote
    boot-update with the flag is refused before any write; the
    `--help` text lists the flag as repeatable. A
    transport config that group
    or others can read is refused before any write, and the config file is
    deleted after a successful bind.
- Integration
  - [ ] A rootless test builds both initramfs flavours from fixtures and
    checks their content lists for the WireGuard or Tor pieces, the Tor client
    binary and onion client authorization key, and the Clevis hook.
- E2E
  - [ ] A QEMU test in CI boots a lim-encrypted Debian guest that unlocks
    from a Tang container over WireGuard.
  - [ ] The same guest unlocks over the Tor test network while its direct
    route to the Tang container is blocked.
  - [ ] With Tang unreachable, the guest falls back to the dropbear prompt
    within the configured timeout.
  - [ ] With Tang unreachable at boot and reachable a minute later, the guest
    unlocks by itself through the retry.
  - [x] With a Tang container that refuses every recovery request, standing
    in for the closed release window of requirement 004, the guest stays at
    the dropbear prompt.
  - [x] The QEMU guest boots with one boot file changed on the disk image,
    and a fake watcher receives the tamper report naming that file.
