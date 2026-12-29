# 008 - GitHub builds real images every week

## User Story

Somebody buys a Raspberry Pi 4, starts `lim --type guided` and answers every
question. Then a package that the distribution changed last week stops the
build, and their disk is already erased. The tests of lim did not see it,
because they build from a small stand-in that never changes.

As that person, I want GitHub to build the same image with the same command
every week, so that a broken build is found and repaired before I meet it.

## Decisions

1 and 2 are operator-confirmed 2026-12-25 (decision `5a6afc1065288890`; do not
re-litigate), 3 to 8 are proposed with this document.

1. **Two images, both for the Raspberry Pi 4**: Raspberry Pi OS Lite and Arch
   Linux ARM. Most users take one of them, and together they use both ways lim
   builds an initramfs (`initramfs-tools` and `mkinitcpio`). Rejected: only
   Raspberry Pi OS Lite, because then nothing real tests the way of Arch; every
   image lim knows, because that takes several hours and foreign servers are
   often slow.
2. **Every week, and when somebody changes this build**: a pull request that
   touches the workflow or its tests runs it too, and everybody with the right
   to start workflows can start it by hand. Rejected: every month, because users
   would meet a broken package before GitHub does; only by hand before a
   release, because nobody looks in between.
3. **The real command, the real image, today's packages**: the build calls
   `lim --type guided` and answers its questions as a user would, on a virtual
   disk. Rejected: a stand-in for the package manager, because the default tests
   have one already and it cannot change; a cache of packages, because it hides
   the change this build looks for.
4. **A runner with an ARM processor**: the programs of the image run natively
   there. Rejected: emulation, because it takes hours and stops at errors of
   its own.
5. **The finished disk is checked, not started**: the test opens the disk after
   lim has ended and reads what a start needs. Rejected as a condition: a start
   in an emulated Raspberry Pi, because the emulated boards differ from a
   Raspberry Pi 4. The task tries it once, for two hours at most, and writes
   down the result.
6. **A red run is the message**: the workflow has read-only rights and no
   secret. Its log names the step that failed. Rejected: an issue for every
   failure, because the workflow would need the right to write.
7. **GitHub may stop the clock**: in a public repository it switches a schedule
   off after 60 days without activity. `gh workflow enable` starts it again.
   Rejected: a commit by a machine only to look active, because it would need
   the right to write and says nothing about lim.
8. **The start file is read from the file that chooses it**: on a Pi 4 that is
   `boot.scr` where the disk has one and `config.txt` leaves the firmware to
   start U-Boot as `kernel8.img`, as on Arch Linux ARM, and `config.txt`
   otherwise. Rejected: only `config.txt`, because it does not name the
   initramfs of a system that U-Boot starts.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Write requirement 008"] --> P2{"✅ Operator approves?"}
        P2 -- "✏️ corrections" --> P1
    end
    P2 -- "🤖 yes" --> A1
    subgraph A["🐧 A · Arch Linux ARM"]
        A1["🌐 Run make test-guided-arch with today's image"]
        A1 --> AT{"🧪 lim ends with 0?"}
        AT -- "🔴 no: smallest repair, with an offline test" --> A1
    end
    AT -- "🟢 yes" --> B1
    subgraph B["🍓 B · Raspberry Pi OS Lite"]
        B1["💽 Build with the profile pi4 on a virtual disk"]
        B1 --> B2["🔍 Read the finished disk"]
        B2 --> BT{"🧪 Every proof holds?"}
        BT -- "🔴 no: smallest repair, with an offline test" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["📅 C · Weekly run"]
        C1["🛠️ Workflow with both builds"]
        C1 --> CT{"🧪 Green on the pull request?"}
        CT -- "🔴 no: fix" --> C1
        CT -- "🟢 yes" --> CF{"💬 Operator feedback?"}
        CF -- "✏️ changes" --> C1
    end
    CF -- "👍 fits" --> D1["🏁 Review, commit with operator OK, hand-over"]
```

## Acceptance Criteria

### Build

- [x] `lim --type guided --profile pi4` builds Raspberry Pi OS Lite on a virtual
  disk, with the real download and today's packages, and ends with 0.
- [x] `lim --type guided` does the same with today's Arch Linux ARM image for
  the Raspberry Pi 4.
- [x] Both downloads pass lim's own check, by checksum or signature, before
  anything is written.
- [x] After each build no mount, no open mapping and no process of the image is
  left on the runner.
- [x] Reading the host keys of the downloaded image leaves no loop device and no
  mount behind (`test_a_loop_device_left_by_reading_the_downloaded_image_is_found`,
  `test_a_mount_left_by_reading_the_downloaded_image_is_found`).

### Finished disk

Each point holds for both images.

- [x] The root is encrypted with LUKS and opens with the passphrase given to
  lim.
- [x] `fstab`, `crypttab` and the kernel command line name the UUIDs of this
  disk and no other device.
- [x] The initramfs of every installed kernel holds dropbear, Tor, cryptsetup
  and the public key given to lim as the authorized key.
- [x] The SSH host keys that came with the image are gone.
- [x] The log says how many host keys the downloaded image brought, also when
  it brought none (`test_the_log_says_how_many_host_keys_the_image_brought`).
- [x] lim saved the unlock record, and the pinned host key is the one in the
  initramfs.
- [x] A Pi 4 loads the checked initramfs
  (`test_a_start_file_that_the_pi_does_not_load_is_refused`; both builds of the
  weekly run 52378981206 passed this check).
- [x] The onion address of the saved record is the one in the initramfs
  (`test_a_saved_record_with_another_onion_address_is_refused`; the same run).

### Workflow

- [x] `.github/workflows/cron-weekly-image.yml` runs once a week at an odd
  minute, by hand, and on a pull request that changes the workflow or the
  tests of these builds.
- [x] It has the right `contents: read` only, uses no secret and never runs
  twice at the same time for one branch.
- [x] Each build is a job of its own with a time limit, measured once and set to
  at least one and a half times that value.
- [x] A job looks for enough free space before it starts to build and says so
  when there is too little.
- [x] The log of a red run names the step of lim that failed, and holds no
  passphrase and no private key.

### Tests

- Unit
  - [ ] Every repair in lim that these builds make necessary has a test without
    network that fails without the repair.
- Integration
  - [ ] n/a: the flow needs a block device, a mount and a chroot, so it is
    covered one level up with root.
- E2E
  - [x] The test of the finished disk fails and names the cause when dropbear is
    missing from the initramfs, and when one UUID is wrong.
  - [x] Both builds carry the markers `e2e_root` and `e2e_net` and have a make
    target; `make test`, `make test-e2e-root` and `make test-tor` do not run
    them, and the README lists them.
  - [x] The check refuses a disk on which a Pi 4 would load no initramfs or
    another one (`test_another_start_file_or_none_is_refused`).
  - [x] The check refuses an initramfs that answers at another onion address
    than the saved one
    (`test_an_initramfs_that_answers_at_another_address_than_the_saved_one_is_refused`).
  - [ ] n/a for the start of a real Raspberry Pi: GitHub has none.
