# 007 - Clear dialogues in every lim command

## User Story

Somebody has a new Raspberry Pi, types `lim`, answers a few questions and gets
an encrypted device that can be unlocked from afar. lim's questions and
messages were written one by one over years: some are misspelled, some alarm
although nothing is wrong, and one promises something that is not true. As that
person I want every command to read like one calm guide that says what comes,
asks one clear question at a time and says after a failure what happened, in
which state the disk is and what to do next.

## Decisions (operator-confirmed 2026-12-24; do not re-litigate)

Requirement 009 decides what the storage commands do. This one decides only how
all commands speak. Where the two meet, 009 counts.

1. **Plain text**: lim prints lines and reads lines, so a pipe, a log and a
   screen reader get the same dialogue as a terminal. Colour only repeats what
   the text says, and `NO_COLOR` turns it off, also through `sudo`. Rejected: a
   menu library or a drawn screen, because both add a dependency and break
   pipes and screen readers.
2. **One question format**: every yes/no question ends with `(y/N)`. `y` and
   `yes` mean yes, `n`, `no` and Enter mean no, in any case. lim asks again
   after any other answer. The question about zeros takes a number of blocks
   too. Where an answer erases a disk, lim says what `y` and `n` do. Rejected:
   counting an unknown answer as no, because `ja` to "Should the system be
   encrypted?" then writes an unencrypted disk.
3. **Ask again instead of ending**: an answer lim cannot use, such as an unknown
   disk, a number that is not in the list, a missing key file or two passwords
   that differ, is asked again with the reason. Rejected: ending lim, because
   one typing error then costs all earlier answers. Not changed: a wrong name
   under the plan, a disk in use, an encrypted disk and the disk of the running
   system still end lim, and so does every refusal of requirement 009. An image
   file lim cannot unpack, a system `guided` or `image` cannot encrypt and a
   file name `restore` does not find end it too. Added after the confirmation:
   when the answers come from a pipe, lim asks nothing again. Where it would
   ask a terminal again, also in decision 2, it ends with a failure and does
   not show that answer. The next line belongs to another question and can be a
   password, and lim would print it as an unknown disk or hostname.
4. **Every question before the work**: `guided` and `image` ask for all they
   need, check the tools and say that no question follows. Only then they
   download and write. `image` therefore asks about "the login user" without
   the name, which stands only in the image. Rejected: questions in between,
   because the user has to stay at the screen for a build that takes long; the
   name of the user in the question, because lim would have to unpack the image
   first. A system with several login users is refused, because lim would have
   to guess. When the programs on the disk need `qemu-user-static` only during
   the work, lim stops with the reason instead of asking. Not changed: when
   `image` leaves an encrypted disk as it is, `cryptsetup` asks for its
   passphrase during the work, and with a Tang server `clevis` can ask for it
   near the end, also on a new disk. lim then says who can still ask and when,
   instead of promising that no question follows.
5. **lim asks for a new passphrase itself**: lim asks for the passphrase of a new
   disk twice and gives it to `cryptsetup` on its standard input, never as an
   argument and never in a message. The `YES` in capital letters that
   `cryptsetup` wanted goes away with that; the name typed under the plan stays
   the one confirmation. Rejected: the questions of `cryptsetup`, because they
   come up to six times and long after lim's last question; a key file, because
   it leaves the passphrase on a disk. A passphrase of more than 512 bytes is
   asked again, because `cryptsetup` reads no more where a user types it later.
   Not changed: `mount`, `single-boot`, `raid1-boot`, `chroot` and offline
   `boot-update` let `cryptsetup` ask for an existing passphrase.
6. **One passphrase for both disks of `raid1`**: the two disks open only
   together, so a second passphrase protects nothing. Rejected: one question per
   disk, because the user types four times for the same protection.
7. **`raid1` wants two different disks**: lim refuses a second disk that is the
   first one or a part of it, and asks for the second disk again. Rejected:
   ending lim there, because the first answer was fine.
8. **Paths belong to the user who typed them**: `~` is the home of the user who
   started lim, and lim saves the path of the SSH key from the root folder on.
   Rejected: the home of root, because lim starts itself again through `sudo`
   without telling the user. Not changed: a plain name in `backup` and
   `restore` is a file in the folder in which lim was started.
9. **Missing tools stop lim before it erases a disk**: `guided`, `single`,
   `raid1`, `mount`, `single-boot` and `raid1-boot` check their tools before
   they change anything, `image` as soon as it knows whether the image is
   written. `mount` and `single-boot` need the `btrfs` tool only for a Btrfs
   disk, so they ask for it when they know the file system. The message names
   every missing tool. Rejected: installing them,
   because package names differ between distributions. Not changed: lim offers
   to install `qemu-user-static` for programs of another processor, now before
   the image is written.
10. **What happened, then the state, then the next step**: a failure is told in
    this order and once. `guided` and `image` say that no disk was changed, that
    lim has begun to erase this disk, or that this disk is changed but not
    finished; they clean up first, so that these lines stand last. The commands
    of requirement 009 first say what happened, then undo
    the run, then name what is left with the command that removes it. A disk
    that already got zeros is never called undone, a copy that is complete is
    called complete, and `single-boot` promises no mount at the start when a
    line it keeps says `noauto`. Rejected: only the text of the failure, because
    the user cannot see whether the old data still exist; both reports for one
    failure, because they say the same twice.
11. **Leaving the shell of `chroot` is no failure**: lim ends with 0 whatever the
    last command in the shell returned, also after a Ctrl+C typed there.
    Rejected: passing its exit code on, because `exit` after a mistyped command
    then looks like a broken disk.
12. **Commands lim runs stay visible, but quiet**: each is one dimmed line that
    starts with `Running:`, a blank line stands before every question, and lim
    cleans up only what it mounted. Rejected: hiding the commands, because they
    are the best trace after a failure. Not changed: what `fdisk` prints itself.
13. **One word for one thing**: a *disk* is the storage lim writes, a *device* is
    the machine it goes into, a *device name* is a name such as `sda`. A
    *passphrase* unlocks a disk, a *password* logs a user in. Rejected: "device"
    for all three, because "put the device into the device" helps nobody. Not
    changed: the plan of requirement 005 and the refusals of requirement 009
    keep their words.
14. **`remote-unlock` says how it ended**: lim ends with 0 only when the device
    took the passphrase. The exit code of `ssh` alone does not tell: the shell
    of `mkinitcpio-utils` ends with 0 after a wrong passphrase. So lim also
    reads what the device prints while it passes it on, without a terminal also
    its error channel, because that shell then asks nothing. Rejected: a second
    connection as a test, because it takes long over Tor and meets the same
    host key in the running system. A typed address without a pinned host key
    is refused right away, before the other questions.
15. **A stop is named by its signal**: Ctrl+C, a request to end (`SIGTERM`) and
    a closed terminal (`SIGHUP`) each have their own sentence, in every command.
    Rejected: one sentence for all, because "Stopped by Ctrl+C." is untrue when
    nobody pressed it.

## What Changes for Scripts

A script that pipes answers into lim, or waits for its texts, has to change:

- `guided` no longer waits for Enter first; "Continue? (y/N)" is its first
  question. The empty line of an old script answers it with no, and lim ends
  with 0 without a change.
- `image` asks whether to download again only when it has the image already,
  and for a file system only when it configures the system. The answers of an
  old script move to other questions; without encryption an old `n` can then
  answer "Should the image be written to", and lim ends with 0 without writing.
- The new passphrase is asked by lim, twice, before the work. The `YES` for
  `cryptsetup` is gone. In a pipe it comes from the pipe.
- The login password comes from the pipe too. Before, lim asked for it at the
  terminal when there was one, although the other answers came from a pipe.
- `remote-unlock` ends with 1 when the device did not confirm the passphrase;
  before, it ended with 0 in every case. `chroot` ends with 0 whatever its last
  command returned. A command that is ended by `SIGTERM` or `SIGHUP` while it
  asks ends with 1.
- What lim does not ask for stays in the pipe: the passphrase that `ssh` or
  `cryptsetup` asks for can follow the answers. Before, lim read the whole pipe
  and the other program got nothing. `chroot` and `boot-update` can ask after
  that passphrase whether to install `qemu-user-static`, `boot-update
  --remove-tang-unlock` whether the last way to unlock from afar may go
  (requirement 003), and `raid1-boot` whether a missing disk was the lost one of
  the RAID1 (requirement 009).
- `Y` and `yes` count as yes; before, only `y` did.
- Where lim asks a terminal again, it ends with a failure when the answers come
  from a pipe. It neither shows that answer nor takes the next line. Before, a
  word that is no answer meant no.
- For a saved device, `remote-unlock` takes from a pipe only an IP address, a
  name with a dot or the name of the device as its address; an empty line means
  the saved one. Any other word can be the passphrase in the wrong line, and
  ends lim with 1.

`README.md` tells users the same. A plan that is not confirmed and a no to
something lim cannot go on without, such as an image without verification, still
end with 1. `boot-update --check` still ends with 1 for an old boot side and
with 2 after a failure or a stop. Rejected: ending with 1 after every no,
because a no is no failure.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📖 Read requirement 009 and the storage commands"]
        P1 --> P2["🔎 Compare the earlier change with them, place by place"]
        P2 --> P3["📋 Write requirement 007"]
    end
    P3 --> A1
    subgraph A["🧩 A · Shared parts"]
        A1["❓ lim/core/ui.py: one question format, new secrets twice"]
        A1 --> A2["💽 lim/core/device.py: choose a disk, remember what was erased"]
        A2 --> A3["🧯 lim/cli.py: failure, state of the disk, next step"]
        A3 --> AT{"🧪 Unit tests green?"}
        AT -- "🔴 no: fix" --> A1
    end
    AT -- "🟢 yes" --> B1
    subgraph B["🗣️ B · Commands"]
        B1["🍓 guided and image: every question first"]
        B1 --> B2["🔐 storage commands: words on top, steps untouched"]
        B2 --> B3["📡 remote-unlock: a true result"]
        B3 --> B4["📚 --help, README, skills"]
        B4 --> BT{"🧪 Integration and E2E green?"}
        BT -- "🔴 no: fix" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["🤝 C · Hand-over"]
        C1["🎙️ Record every dialogue: terminal 80x24 and pipe, and read it"]
        C1 --> C2{"💬 Owner accepts?"}
        C2 -- "✏️ changes" --> B1
        C2 -- "👍 yes" --> C3["🏁 Review and merge"]
    end
```

## Acceptance Criteria

### Questions

- [x] A yes/no question takes `y`, `yes`, `n`, `no` and Enter in any case and
  repeats itself after any other answer; a unit test proves it.
- [x] When the answers come from a pipe, lim ends with a failure where it would
  ask a terminal again. It does not show that answer and leaves the next line in
  the pipe; unit tests prove it for every question that repeats itself.
- [x] A piped line that is no address, but stands where `remote-unlock` asks for
  one, is not shown and reaches no program; a unit test proves it.
- [x] The question about zeros takes `y`, `yes`, `n`, `no`, Enter and a number of
  blocks, does what each of them says and repeats itself after any other
  answer; unit tests prove it.
- [x] A new passphrase and a new password are asked again until both entries are
  equal and are not shown where lim can hide them; unit tests prove it, also for
  `guided` and for `image`.
- [x] An unknown disk name, an unknown entry of a list, a hostname with
  characters it may not have, a key file that does not exist and a private key
  are each asked again; unit tests prove it.
- [x] `image` takes `linux` in any case and never reads an empty answer as another
  operating system; a unit test proves it.
- [x] `guided`, `image`, `single` and `chroot` ask again when the name is a
  partition and not a whole disk; a unit test proves it.
- [x] `guided`, `image`, `single` and `raid1` ask no question after "That was the
  last question"; unit tests and the root end-to-end tests prove it
  (`test_no_question_comes_after_the_last_one_and_the_work_is_done`,
  `test_the_new_passphrase_reaches_cryptsetup_only_on_its_input`; every
  dialogue of `tests/e2e/_dialog.py` fails on such a question).
- [x] A system that `image` or `guided` cannot encrypt, such as RetroPie, whose
  kernel starts without an initramfs, ends lim before anything is erased, and
  `guided` before it asks for the disk
  (`test_encryption_without_a_configuration_path_is_refused_before_any_write`,
  `test_an_image_lim_cannot_encrypt_is_refused_before_the_disk_question`,
  `test_image_flow_refuses_to_encrypt_an_image_it_cannot_boot`).
- [x] `--auto-confirm` skips only the Enter that starts a command and the
  question whether the last way to unlock from afar may go, which lim then only
  says (`test_a_removal_without_questions_says_it_and_goes_on`). The typed
  name of the disk is still asked.

### Passphrase

- [x] `guided`, `image`, `single` and `raid1` ask for the new passphrase before
  they erase anything and pass it to every `cryptsetup` call on standard input;
  unit tests assert that no argument and no output holds it.
- [x] lim says so before it reads a secret that it cannot hide; a unit test proves
  it.
- [x] A secret comes from the pipe when the other answers do, whole or not at
  all, and what lim does not ask for reaches the program it starts; unit tests
  prove both.
- [x] `single` with a full overwrite finishes; a root end-to-end test proves it
  on a loop device (`test_single_drive_keeps_data_across_mount_cycles[y]`).

### Failures

- [x] No failure, Ctrl+C, end of input, closed pipe or missing standard stream
  ends in a Python traceback; unit tests prove each.
- [x] `SIGINT`, `SIGTERM` and `SIGHUP` each end a command with their own sentence;
  a unit test proves it.
- [x] A pipe that closes while lim works stops no clean-up, and the failure is
  shown on the terminal; a unit test proves it.
- [x] A second Ctrl+C stops neither the clean-up nor the report; unit tests prove
  both.
- [x] After a failure `guided` and `image` print either that no disk was changed
  or which disk is unfinished; `single` and `raid1` print that nothing was
  changed, that everything is undone, or what is left; unit tests prove it.
- [x] A failure is printed once: before the undo starts in the commands of
  requirement 009, and after the clean-up in the others; unit tests prove it.
- [x] The clean-up unmounts only folders that are mounted.

### Single commands

- [x] `guided` saves the full path of the SSH key when the user typed `~/` or a
  relative path; a unit test proves it.
- [x] `remote-unlock` ends with 1 and a sentence after a refused connection, after
  a connection that was cut and after a passphrase the device did not take, for
  both kinds of images; a unit test proves the exit code, end-to-end tests
  against a local `sshd` prove the rest.
- [x] `remote-unlock` asks again for a number that is not in the list, and refuses
  a typed address without a pinned host key before the next question; unit tests
  prove both.
- [x] `chroot` copies no qemu into an image this machine runs by itself and
  offers to install it for one it cannot run; unit tests prove both.
- [x] `chroot` ends with 0 after a failed last command and after a Ctrl+C in its
  shell; unit tests prove both.
- [x] `raid1` never accepts one disk twice; a unit test proves it.
- [x] `umount` closes a RAID1 whose disks are partitions; a unit test proves it.
- [x] A missing tool is named before the first question about a disk in `single`,
  `raid1`, `mount`, `single-boot` and `raid1-boot`; a disk without Btrfs needs no
  `btrfs` tool; unit tests prove both.
- [x] A download writes one line into a pipe or a log and its bar only on a
  terminal; a unit test proves it.
- [x] `backup` still refuses an existing file and an unfinished one; the tests of
  requirement 009 prove it (`test_backup_never_overwrites_an_image`).

### Help

- [x] `lim --help` starts with how to start, lists every key of `COMMANDS` with
  one sentence and groups the flags by command.
- [x] The command table in `README.md` holds the same commands as `COMMANDS`,
  checked by a lint test under `tests/lint/`.
- [ ] The security notes in `README.md` and `lim --help` claim what they claimed
  before (read against the state before this requirement: the notes on the
  tamper check and on Tang name more limits now and promise nothing new).

### Tests

- Unit
  - [x] Shared parts in `tests/unit/cli/test_dialogue.py`, storage commands in
    `tests/unit/cli/test_storage_dialogues.py`, image commands in
    `tests/unit/image/setup/`; they check behaviour, not a wording.
- Integration
  - [x] `tests/integration/test_guided_profile_integration.py` runs `guided` up
    to a wrong typed name and asserts that lim says that no disk was changed.
- E2E
  - [x] The scripted dialogues in `tests/e2e/storage/` and `tests/e2e/image/`
    answer the new questions in their new order
    (`test_single_drive_keeps_data_across_mount_cycles`,
    `test_signed_arch_tarball_lands_on_a_luks_root_with_the_pi_configured`).
  - [ ] n/a for the reading itself: whether a text is clear is judged by a
    person on the recorded dialogues.
