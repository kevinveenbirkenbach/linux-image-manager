# 005 - Agent skills for hardware setup with lim

## User Story

As a user who does not know lim's flags, I want to ask my agent to set up my
Raspberry Pi, x86 mini-PC or server through skills shipped in the lim
repository, so that I get an encrypted, remotely unlockable machine and can
unlock, repair and update it later without reading lim's code.

## Decisions (operator-confirmed 2026-12-21; do not re-litigate)

1. **Small task skills**: one skill per job, each loading only its own text.
   Rejected: one umbrella skill, because it loads all text every time and
   routes jobs wrongly; end-to-end onboarding only, because it misses daily
   operations; task skills plus an onboarding skill on top, because it is the
   most effort now and can follow later. A step that several skills share
   is a skill of its own that they call (pick 22fe285b): `lim-select-device`
   identifies the disk for `lim-setup-device`, `lim-rescue` and
   `lim-boot-update`, and `lim-setup-device` hands the first boot to
   `lim-unlock`. Rejected: a skill per step, because profile choice has a
   single caller; one setup skill repeating both steps, because the device
   step and the unlock step then live in several places.
2. **MVP `lim-setup-device`**: a guided encrypted flash wrapping
   `lim --type guided`. It interviews the device (by-id path, never the host's
   root disk), distribution and architecture, SSH keys and Tor unlock, flashes
   the encrypted image and prints the unlock command. Rejected as first skill:
   `lim-unlock`, only useful once a box exists; `lim-doctor`, delivers no
   machine; `lim-onboard`, the biggest first build.
3. **Phase 2 operations bundle**: `lim-unlock` (`lim --type remote-unlock`),
   `lim-rescue` (unlock, mount, chroot, lock; refined by decision 14) and
   `lim-boot-update` (`lim --type boot-update`, offline per requirement 001 or
   remote per requirement 002; refined by decision 15). Rejected for phase 2:
   the storage bundle (`single`, `raid1`, `single-boot`, `raid1-boot`); the
   self-unlock bundle, still in PR #37; all three bundles at once.
4. **Hardware profiles in the repo**: one small YAML per known board or
   machine (Raspberry Pi 4, Raspberry Pi 5, x86 mini-PC, RAID1 server) with
   architecture, distribution, partition layout and the answers the skill
   proposes, referencing catalog keys of `lim/distributions.yml`. New hardware
   is one profile added by pull request. Rejected: interviewing every time,
   slow and error-prone; auto-detection, new detection code and its risks.
5. **Dry-run plan and typed device name**: every destructive skill first
   prints a plan (device by-id path, model, size, partitions, what is erased)
   and proceeds only after the user types the device name; the host's root
   disk is refused. Rejected: typed confirmation without a plan; a plan with
   yes/no only, one keystroke away from erasing the wrong disk.
6. **Skill location**: skills live in the lim repository as
   `skills/<name>/SKILL.md`, with helper scripts beside them, versioned with
   the lim code they drive; `make install-skills` links them into
   `~/.agents/skills` and `~/.claude/skills`. Rejected: the central
   `kevinveenbirkenbach/skills` repository, because skill and lim versions can
   drift apart; installing through pkgmgr together with lim, because it needs
   a pkgmgr change first.
7. **Hardware profiles in lim**: lim package data at `lim/profiles/<name>.yml`
   (path refined by decision 9) next to `lim/distributions.yml`; lim owns the
   schema, loads and validates the profiles, and a unit test checks every
   profile against the catalog; the skills only read them. Rejected: profiles
   next to the skills and owned by the skills, because nothing in lim's tests
   would catch a profile naming a missing catalog image.
8. **Device safety in lim**: lim itself refuses the disk that holds the
   running root (including its `/dev/disk/by-id/` aliases) for every
   destructive command and gains a plan step that prints the device by-id
   path, model, size, partitions and what gets erased, then asks for the typed
   device name; the skills call it (scope refined by decision 13). Rejected: a
   helper script shipped only with the skills, because a user running lim
   directly would get no root-disk guard (`select_device` in
   `lim/core/device.py` today takes a kernel name and does not refuse the root
   disk).
9. **Profile location (limit-safe)**: profiles are package data at
   `lim/data/profiles/<name>.yml`, because `lim/` already holds 12 entries,
   the folder limit; the loader is `lim/core/profiles.py`. lim still owns the
   schema (decision 7). Rejected: a new `lim/profiles/` folder, because it
   breaks the 12-entry limit; moving the catalog into a `lim/catalog/`
   package, because it changes cited paths; a `.qualityignore` exemption,
   because it weakens the limit.
10. **Test placement**: new unit tests go into existing `tests/unit`
    subpackages that have room and mirror the code they test; no new test file
    sits at the top level of `tests/unit`. Rejected: regrouping `tests/unit`
    first, because it is a separate refactor; an exemption, because it weakens
    the limit.
11. **Hand-over**: the skill reads the profiles through a new
    `lim --type profiles` (no root) and proposes the answers, then prints
    `sudo lim --type guided --profile <name>` for the user to run in their own
    terminal; lim itself asks the passphrases and the typed device name, and
    the agent never types for the user. Rejected: an answers file for lim,
    because it is more code and still needs a TTY. Changed 2026-12-22: the
    skills print the commands without `sudo`; lim asks for root itself, and
    `sudo` does not find `~/.local/bin/lim` on Debian, Ubuntu and Fedora.
12. **Image fields only for image commands**: distribution and catalog
    reference are required only for profiles whose command writes an image
    (`guided`, `image`). The x86 mini-PC profile names `image` (unencrypted)
    and the skill stops with that command and a note that encryption is
    Raspberry Pi only today; the RAID1 server profile names `raid1`. Rejected:
    shipping only the Raspberry Pi profiles now, because it leaves the other
    two machine types without a profile.
13. **Which commands get what**: lim refuses the running root disk for every
    command that selects a device; the plan step with the typed name runs for
    erasing commands (`guided`, `image`, `single`, `raid1`) with the sentence
    'the whole device is erased' and for offline `boot-update` with its own
    sentence 'rewrites the boot partition'; `backup`, `chroot` and `mount` get
    only the refusal. Rejected: the plan only for erasing commands, because
    offline `boot-update` also writes to the device.
14. **`lim-rescue` runs `lim --type chroot` only**: that command unlocks LUKS,
    mounts boot and root, opens a shell and closes everything on exit. This
    replaces 'unlock, mount, chroot, lock' in decision 3, because lim's
    `lock`/`unlock` are encfs commands and `mount`/`umount` open partition 1
    as a data drive. Rejected: keeping `mount`, `chroot` and `umount`, because
    it opens the wrong partition and leaves mappers open.
15. **`lim-boot-update` offline only now**: `--check` first, then the offline
    update with the plan step; the remote path is added when requirement 002
    lands. Rejected: waiting with the skill until 002, because the offline
    path already works. Changed 2026-12-22: 002 has landed, so the skill also
    updates a running device over SSH.
16. **Skill-text checks as lint tests**: the checks 'every `lim --type` named
    in `skills/` exists in `COMMANDS`' and 'no YAML parsing in `skills/`' live
    under `tests/lint/` as repository-shape lint (like
    `tests/lint/test_file_length.py`), not as behaviour tests. Rejected:
    dropping them, because nothing else catches a skill naming a missing
    command.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Write requirement 005"] --> P2{"✅ Approved?"}
        P2 -- "✏️ corrections" --> P1
    end
    P2 -- "🤖 yes" --> A1
    subgraph A["🧩 A · Hardware profiles in lim"]
        A1["📐 lim owns the schema: loader and validator in lim/core/profiles.py"]
        A2["🍓 lim/data/profiles/*.yml: Pi 4, Pi 5, x86 mini-PC, RAID1 server"]
        A1 --> A2
        A2 --> A3["🔗 Resolve catalog keys, image commands only"]
        A3 --> A4["📃 lim --type profiles lists the profiles, no root"]
        A4 --> AT{"🧪 Unit tests green?"}
        AT -- "🔴 no: fix" --> A1
    end
    AT -- "🟢 yes" --> S1
    subgraph S["🛡️ S · Device safety in lim"]
        S1["🛡️ lim refuses the running root disk, every device command"]
        S1 --> S2["🖨️ lim plan step for erasing commands and offline boot-update"]
        S2 --> S3["⌨️ lim asks for the typed device name"]
        S3 --> ST{"🧪 Unit tests green?"}
        ST -- "🔴 no: fix" --> S1
    end
    ST -- "🟢 yes" --> B0
    subgraph B["💽 B · lim-setup-device MVP"]
        B0["📦 skills/lim-setup-device/SKILL.md and make install-skills"]
        B0 --> B1["🗣️ Read lim --type profiles, propose answers, lim-select-device"]
        B1 --> B2{"🖥️ Profile command is guided?"}
        B2 -- "❌ no" --> B5["🛑 Stop, name the command and the Raspberry Pi note"]
        B2 -- "✔️ yes" --> B6["📋 Print lim --type guided --profile name"]
        B6 --> B7["👤 User runs it: lim plan, typed name, passphrases"]
        B7 --> B8["🧅 Skill hands the first boot to lim-unlock"]
        B8 --> BT{"🧪 Integration and E2E green?"}
        BT -- "🔴 no: fix" --> B1
        BT -- "🟢 yes" --> BF{"💬 User trial feedback?"}
        BF -- "✏️ changes" --> B1
    end
    BF -- "👍 fits" --> C1
    subgraph C["🛠️ C · Operations skills"]
        C1["🔓 lim-unlock: remote-unlock"]
        C2["🚑 lim-rescue: lim --type chroot only"]
        C3["🔄 lim-boot-update: --check, then the offline or the remote update"]
        C1 --> C2
        C2 --> C3
        C3 --> CT{"🧪 Integration and E2E green?"}
        CT -- "🔴 no: fix" --> C1
        CT -- "🟢 yes" --> CF{"💬 Operator feedback?"}
        CF -- "✏️ changes" --> C1
    end
    CF -- "👍 fits" --> D1
    subgraph D["🤝 D · Hand-over"]
        D1["📚 README section: install skills, add a profile"]
        D1 --> D2["👤 A user sets up a real device unaided"]
        D2 --> DF{"💬 Operator accepts?"}
        DF -- "✏️ changes" --> D1
    end
    DF -- "👍 yes" --> D3["🏁 Review, commit with operator OK, hand-over"]
```

## Acceptance Criteria

### Skill set

- [x] The repository holds the skills `lim-setup-device`,
  `lim-select-device`, `lim-unlock`, `lim-rescue` and `lim-boot-update`
  (beside the four of [010](010-help-skills.md)), each as
  `skills/<name>/SKILL.md` whose front matter carries `name` and
  `description`
  (`test_every_skill_front_matter_names_itself_and_describes_itself`; the five
  folders lie below `skills/`).
- [x] Every skill another skill calls by name exists under `skills/`,
  checked by a lint test under `tests/lint/`.
- [x] `make install-skills` is a Makefile target; after it, `ls -l
  ~/.agents/skills/lim-setup-device ~/.claude/skills/lim-setup-device` shows
  symbolic links into the repository's `skills/` directory.
- [x] A second `make install-skills` run exits 0 and leaves the links
  unchanged.
- [x] Every `lim --type <command>` named in `skills/` is a key of `COMMANDS` in
  `lim/cli.py`, checked by a lint test under `tests/lint/`.
- [x] The README names `make install-skills` and the steps to add a hardware
  profile.

### Hardware profiles

- [x] `lim/data/profiles/` holds one YAML file each for Raspberry Pi 4,
  Raspberry Pi 5, x86 mini-PC and RAID1 server, and the files ship as lim
  package data. Both Raspberry Pi profiles use Raspberry Pi OS, because
  `guided` did not finish with Arch Linux ARM before
  [006](006-guided-arch.md)
  (`test_every_shipped_profile_resolves_against_the_catalog`,
  `test_an_installed_lim_has_every_file_it_reads`).
- [x] Unlocking an encrypted Raspberry Pi OS disk takes at most a quarter of
  the memory of a 512 MB board, because the kernel, the initramfs and Tor need
  room too; a unit test checks every Raspberry Pi OS image of the catalog
  (`test_a_disk_opens_with_a_quarter_of_512_mb`,
  `test_cryptsetup_gets_the_memory_cost_of_the_image`).
- [x] The loader lives in `lim/core/profiles.py`, and `lim/` holds no more than
  12 entries.
- [x] Every profile names architecture, partition layout, the lim command it
  uses and the proposed answers; a profile missing one of these fields fails
  the profile unit test.
- [x] A profile whose command is `guided` or `image` also names distribution
  and catalog reference; a profile whose command is `raid1` needs neither.
- [x] The x86 mini-PC profile names `image` and the RAID1 server profile names
  `raid1` (`test_a_profile_for_another_command_is_refused_by_guided`).
- [x] Every catalog reference in a profile resolves to an existing key of
  `lim/distributions.yml` (for example `arch_rpi_images` `"4"` or
  `raspios_images` `lite64`); an unknown key fails the profile unit test.
- [x] `lim --type profiles` lists every profile name, exits 0 and needs no
  root.
- [x] `lim --type guided --profile <name>` pre-selects the choices of that
  profile in guided; an unknown profile name exits non-zero.
- [x] No file under `skills/` parses YAML, checked by a lint test under
  `tests/lint/`.

### Device safety in lim

- [x] lim refuses the disk holding the running `/` mount, including every
  `/dev/disk/by-id/` alias of it, for every command that selects a device; a
  unit test proves it with a fake `lsblk` and `findmnt` output
  (`test_root_disk_is_refused`, and for every command
  `test_the_disk_of_the_running_system_is_refused_by_its_link_too`).
- [x] Every command with a plan step also refuses a device in use: one with a
  mounted partition or mapper, or one the kernel refuses to open exclusively
  because swap, LUKS, LVM, RAID, btrfs or ZFS holds it. This covers what the
  root-disk check cannot name: a ZFS root, the further disks of a btrfs root
  and the stick of a live system. Unit tests prove both refusals, and the root
  end-to-end test of `raid1` proves them on the two disks of a mounted array.
- [x] Each refusal prints a message naming the refused device and exits
  non-zero before the plan of that device is printed and before anything is
  written (the same tests, `test_a_mounted_device_is_refused_before_the_plan`
  and `test_a_device_another_program_holds_is_refused_before_the_plan`).
- [x] The plan step runs for `guided`, `image`, `single` and `raid1` and prints
  the by-id path, model, size, current partitions and the sentence 'the whole
  device is erased'; a unit test asserts each of these fields in the output
  (`test_the_plan_shows_what_is_erased_before_the_name_is_typed`).
- [x] The plan step of offline `boot-update` prints the sentence 'rewrites the
  boot partition'; a unit test asserts it
  (`test_a_wrong_typed_name_stops_the_update_before_decrypting`).
- [x] `backup`, `chroot` and `mount` print no plan and ask for no typed name;
  a unit test asserts it
  (`test_backup_image_is_root_only_and_gets_its_name_when_it_is_complete`,
  `test_chroot_opens_a_shell_without_a_plan`,
  `test_mount_asks_only_for_the_device_and_makes_the_folder`).
- [x] A typed name that differs from the device name aborts with a non-zero
  exit and nothing written; a unit test asserts that no write function is
  called.
- [x] The typed name confirms one plugged-in disk, not a device path: right
  after it, and for an erasing command again before the first command that
  writes, lim compares the kernel's number of that disk (`diskseq`) with the
  one it read for the plan and refuses a disk that was unplugged, swapped or
  taken into use since then. Unit tests prove it for every erasing command,
  and a root end-to-end test of `single` proves that a disk swapped in while
  lim asks for the name keeps its data
  (`test_a_disk_changed_after_its_plan_is_not_written`,
  `test_a_disk_swapped_after_the_last_question_is_not_written`,
  `test_restore_writes_no_disk_that_was_swapped_while_its_name_was_typed`,
  `test_a_drive_swapped_in_after_the_plan_keeps_its_data`).
- [x] From the typed name until lim ends no other disk gets the name of the
  confirmed one, because lim keeps that disk open; a root end-to-end test of
  the plan step shows it on a loop device. Not covered: a card swapped in its
  reader while `cryptsetup` itself asks for a passphrase.

### lim-setup-device

- [x] The skill reads the profiles through `lim --type profiles`, offers them as
  choices and proposes their answers before asking anything else (read in the
  text of the skill; trial talks "Raspberry Pi" of 2026-12-29;
  `test_profiles_lists_every_profile_without_root_or_prompt`).
- [x] The skill identifies the device through `lim-select-device`, which asks
  for a `/dev/disk/by-id/` path, answers a kernel name such as `/dev/sda` with
  the matching by-id paths and asks again (read in the text of the skill; trial
  talk "Plugged-in card" of 2026-12-29;
  `test_every_skill_calls_only_existing_skills`).
- [x] Neither skill implements the plan step or the root-disk refusal; both
  stay in lim.
- [x] For a profile whose command is `guided` the skill prints `lim --type
  guided --profile <name>` and does not run it itself (read in the text of the
  skill; trial talks "Raspberry Pi" of 2026-12-29).
- [x] After lim reports that it saved the unlock record and pinned the host key,
  the skill names the saved record and hands the first boot to `lim-unlock`,
  which hands over `lim --type remote-unlock`; without one of the two it shows
  lim's warning instead (read in the text of the skill; trial talks "Raspberry
  Pi" of 2026-12-29: in English lim printed both, in German the warning).
- [x] A profile whose lim command is not `guided` stops the skill, names that
  command and, for the x86 mini-PC profile, notes that encryption is Raspberry
  Pi only today (read in the text of the skill; trial talks "Mini-PC" and "Two
  disks" of 2026-12-29).

### Operations skills

- [x] `lim-unlock` hands over `lim --type remote-unlock` for a saved record and
  lists the saved names in `~/.config/lim/unlocks/` when the name is unknown
  (read in the text of the skill; trial talks "The passphrase is refused" of
  2026-12-29, where the name was unknown).
- [x] `lim-rescue` names `lim --type chroot` as its only lim command, read at
  acceptance; a lint test pinning that text is a text-presence test, which
  the repository's quality check refuses.
- [x] After `lim --type chroot` ends, `lsblk` lists no LUKS mapper and no
  mount that it opened (`test_chroot_closes_the_disk_when_its_shell_ends`).
- [x] `lim-boot-update` hands over `lim --type boot-update --check` first and
  asks for its output (read in the text of the skill; trial talks "After an
  update" and "Plugged-in card" of 2026-12-29).
- [x] `lim-boot-update` hands over the offline update only after the user
  confirms, and that run prints the plan step and asks for the typed device name
  (read in the text of the skill; trial talks "Plugged-in card" of 2026-12-29;
  `test_a_wrong_typed_name_stops_the_update_before_decrypting`).
- [x] For a running device `lim-boot-update` names `lim --type boot-update
  --remote NAME --address HOST --remote-user USER`, first with `--check` and
  only after the user confirms without it (read in the text of the skill; trial
  talks "Running device" of 2026-12-29).
- [x] `lim-boot-update` says that the unlock record was updated only when lim
  reports the record as saved and the host key as pinned (read in the text of
  the skill; trial talk "Running device: new address" of 2026-12-29).

### Tests

- Unit
  - [x] Profile schema, the image-field rule and catalog-key resolution are
    covered by unit tests in `tests/unit/catalog/test_profiles.py`, next to the
    tests of the catalog the profiles resolve against (pick 1e269bcc: no
    `tests/unit` subpackage mirrors `lim/core`, and `tests/unit` is at the
    folder limit; a file of their own, because one file with both would pass
    the line limit); they run without root.
  - [x] The root-disk refusal, the by-id mapping, the plan output, the
    boot-update plan sentence and the typed-name abort are covered by unit
    tests with a fake `lsblk` and `findmnt` output, placed in existing test
    files or `tests/unit` subpackages; no new file sits at the top level of
    `tests/unit` (`test_root_disk_is_refused`,
    `test_by_id_aliases_are_the_links_resolving_to_the_device`,
    `test_the_plan_shows_what_is_erased_before_the_name_is_typed`,
    `test_a_wrong_typed_name_stops_the_update_before_decrypting`).
  - [x] The `COMMANDS` check of every skill and the no-YAML-parsing check live
    under `tests/lint/` as repository-shape lint and run without root.
- Integration
  - [x] A rootless test drives `lim --type profiles` and
    `lim --type guided --profile <name>` against a fake device tree and
    asserts the profile list, the refused root disk, the plan text and the
    aborted run on a wrong typed name (`test_guided_profile_integration.py`).
- E2E
  - [ ] n/a for a CI run of `lim --type guided --profile` with the Raspberry
    Pi 4 profile followed by a Tor unlock (pick 252a75a3): CI cannot boot a
    Raspberry Pi 4 image, as the QEMU harness boots only the Debian guests it
    builds and the e2e image fixtures carry a stand-in rootfs on which the
    initramfs build cannot run. The profile flow is covered by
    `tests/integration/test_guided_profile_integration.py`, the Tor unlock
    path by `tests/e2e/vm/test_qemu_unlock_e2e.py`, and the real Pi by the
    phase D trial.
  - [ ] n/a for the real-hardware trial of phase D: a person on a physical
    device cannot run in CI; the operator's acceptance in phase D replaces it.
