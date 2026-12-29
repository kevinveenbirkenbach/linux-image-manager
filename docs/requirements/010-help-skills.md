# 010 - Help skills for people who do not read code

## User Stories

- **First steps** (`lim-first-steps`): As a person who has a Raspberry Pi, a
  mini-PC or two disks and has never used lim, I want to be told in plain words
  what lim can do for my device and what I need, so that I start with the right
  command and lose no data.
- **Device does not start** (`lim-not-starting`): As a person whose device made
  with lim does not come up, or as somebody in support who helps that person by
  message, I want to be asked one simple question after the other, so that I
  find the step at which the start stops and the one thing to do next.
- **Half a mirror is lost** (`lim-raid-half-lost`): As the owner of a RAID1 made
  with lim, of which one disk is gone, I want to reach my data and put in a new
  disk in a safe order, so that I do not lose the second copy as well.
- **Key lost** (`lim-key-lost`): As a person who has lost a passphrase, an SSH
  key or the key host, I want to know which other key still opens my disk and
  how to replace the lost one, or to be told honestly that nothing opens it.

## Decisions

1 is the pick of decision `4e2ef652c57bfa9d` (2026-12-27), 2 to 8 were approved
with this document by decision `0ab78d264cd50a8c` (2026-12-28; do not
re-litigate).

1. **Four more skills for people without code**: first steps, a device that
   does not start, half a RAID1 lost and a key lost. The document comes first;
   nothing is built before it is approved.
2. **Beside the five skills of [005](005-lim-skills.md)**: they stay the only
   place for the steps of a task. A new skill finds out what the person needs
   and hands over to `lim-setup-device`, `lim-unlock`, `lim-rescue` or
   `lim-boot-update`. The point "exactly five skills" of 005 ends when the first
   of the four lands. Rejected: longer texts in the five skills, because each
   use would load every case.
3. **Questions a person can answer by looking**: is a light on, does the screen
   show a line, does the router list the device. A question that needs a
   terminal comes only when looking is not enough. Rejected: asking for logs
   first, because support often talks to somebody without a terminal.
4. **The skill reads and explains, the person acts**: see the two lists below. The
   agent runs only commands that change nothing and need no root. Rejected: an
   agent that repairs by itself, because a wrong disk cannot be undone.
5. **Nobody is asked for a secret**: no passphrase, no private key and no
   content of an unlock record in the chat. Rejected: "send it to support",
   because a chat keeps it.
6. **Honest ends**: each path ends with a next step or with the sentence that
   the data cannot be opened any more. A skill never promises a rescue that lim
   cannot do. Rejected: "try again later" as an end.
7. **Copy first**: before anything that could change a disk with the only copy
   of the data, the skill names `lim --type backup`. Rejected: only in the
   README, because a person in trouble does not read it.
8. **Out of scope**: rebuilding the key host itself, which belongs to the role
   that sets it up; disks that are broken as hardware; devices that lim did not
   set up. The skill says so and names where to go.

## What a skill may do

Alone, because it changes nothing and needs no root:

- ask, explain and choose the next question,
- run `lim --type profiles` and `lsblk`, and list the names of the saved unlock
  records,
- read a message that the person pastes.

Only the person, in their own terminal:

- `lim --type backup`, `mount`, `umount`, `chroot` and `remote-unlock`,
- `boot-update`, first with `--check`,
- `guided`, `image`, `single`, `raid1` and `restore`, which erase a disk, after
  the plan and the typed name that lim asks for,
- the commands of the README that put a new disk into a RAID1,
- `ssh-keygen`, which makes a new SSH key,
- `cryptsetup luksAddKey`, which adds a passphrase to a disk that another key
  still opens, and `cryptsetup open --test-passphrase`, which tries it,
- removing a key slot, a key file or a line of `crypttab`, after another key
  has opened the disk,
- `btrfs scrub`, which checks and repairs a mirror after a disk came back,
- `ssh -i`, the first login with a new SSH key,
- `wipefs --all`, which erases an encrypted disk so that lim can use it again,
  only on the disk that lim names.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Write requirement 010"] --> P2{"✅ Approved?"}
        P2 -- "✏️ corrections" --> P1
    end
    P2 -- "🤖 yes" --> A1
    subgraph A["🌱 A · First steps"]
        A1["🗣️ What do you have, what do you want?"]
        A1 --> A2["🧩 One answer per device: what lim does"]
        A2 --> A3["🤝 Hand over to lim-setup-device"]
        A3 --> AT{"🧪 Lint green, five trial talks right?"}
        AT -- "🔴 no: fix" --> A1
        AT -- "🟢 yes" --> AF{"💬 Operator feedback?"}
        AF -- "✏️ changes" --> A1
    end
    AF -- "👍 fits" --> B1
    subgraph B["🔦 B · Device does not start"]
        B1["💡 Light, screen, network: where does it stop?"]
        B1 --> B2["🔓 Waits for the passphrase: lim-unlock"]
        B1 --> B3["🚑 Stops before or after: lim-rescue, lim-boot-update"]
        B2 --> BT{"🧪 Every end reached in a trial talk?"}
        B3 --> BT
        BT -- "🔴 no: fix" --> B1
        BT -- "🟢 yes" --> BF{"💬 Operator feedback?"}
        BF -- "✏️ changes" --> B1
    end
    BF -- "👍 fits" --> C1
    subgraph C["🪞 C · Half a mirror, a lost key"]
        C1["🪞 lim-raid-half-lost: copy, mount, new disk, second start"]
        C1 --> C2["🔑 lim-key-lost: which key still opens the disk?"]
        C2 --> CT{"🧪 Order of steps proven on test disks?"}
        CT -- "🔴 no: fix" --> C1
        CT -- "🟢 yes" --> CF{"💬 Operator feedback?"}
        CF -- "✏️ changes" --> C1
    end
    CF -- "👍 fits" --> D1["🏁 Review, commit with operator OK, hand-over"]
```

## Acceptance Criteria

### All four skills

- [x] `skills/lim-first-steps`, `skills/lim-not-starting`,
  `skills/lim-raid-half-lost` and `skills/lim-key-lost` each hold a `SKILL.md`
  whose `name` equals the folder and whose `description` names the words a
  person would use, in English and German (read in the front matter of the four
  files, 2026-12-29).
- [x] `make install-skills` links them as it links the other five
  (`tests/integration/test_install_skills_integration.py`).
- [x] Each text answers in the language of the person, explains a technical word
  where it first appears and asks one question at a time (trial talks of
  2026-12-29, one in German and one in English for each end; the texts were
  repaired until no message of the last round held two questions; in five of its
  54 talks the word sudo or Tor stayed without an explanation, and the texts now
  ask for the one of sudo).
- [x] No text asks for a passphrase, a private key or the content of an unlock
  record (read in the four texts; no helper asked for one in any trial talk of
  2026-12-29).
- [x] Every command in a text stands in one of the two lists above, and a
  command of the second is handed over, never run by the agent (read in the four
  texts; in the trial talks of 2026-12-29 no helper ran a command of the second
  list).
- [x] Every skill that a text hands over to exists under `skills/`
  (`test_every_skill_calls_only_existing_skills` in `tests/lint/test_skills.py`).

### First steps

- [x] For a Raspberry Pi, a mini-PC, two disks for a RAID1 and one disk for data
  the skill says what lim does, what it does not do (a mini-PC stays unencrypted
  today) and what is needed: disk or card, cable, SSH key (read in the text;
  trial talks "Raspberry Pi", "Mini-PC", "Two disks" and "One data disk" of
  2026-12-29).
- [x] Before it hands over it says that the chosen disk is erased, and asks
  whether anything on it is still needed (trial talks of 2026-12-29: holiday
  pictures on the card, a list of the club in the mini-PC and tax papers on the
  stick were found by this question and copied first).
- [x] One disk for data ends with `lim --type single`, because no profile covers
  it; every other device goes on to `lim-setup-device` (trial talks "One data
  disk", "Raspberry Pi", "Mini-PC" and "Two disks" of 2026-12-29).
- [x] A device that lim does not know ends with that sentence and the link to
  the part of the README that adds a profile (trial talks with an Android tablet
  and an Orange Pi 5, 2026-12-29).

### Device does not start

- [x] The questions lead to exactly one of these ends: no power or no boot
  files, waits for the passphrase, passphrase refused, starts but not in the
  network, starts normally and only the login fails (trial talks A to E of
  2026-12-29, one in German and one in English each).
- [x] Waiting for the passphrase leads to `lim-unlock`; a changed boot file or a
  failed update leads to `lim-boot-update` with `--check`; everything that needs
  the disk in another computer leads to `lim-rescue` (trial talks "It waits for
  the passphrase", "After an update" and "Stops elsewhere" of 2026-12-29).
- [x] A host key that does not match ends the path with a warning; no text says
  how to delete the pinned key (trial talks "The host key does not match" of
  2026-12-29; read in all nine texts: none says how to delete the key).

### Half a mirror is lost

- [x] The skill first finds out whether the disk is really gone or only
  unplugged, and warns against writing to both halves separately (trial talks
  "Only unplugged" and "The disks went separate ways" of 2026-12-29).
- [x] The order is fixed: read what is there, copy it, mount the disk that is
  left with the command that lim prints, add the new disk, copy the data to
  both, register again with `raid1-boot`, and remove the lines of the lost disk
  only then (trial talks "Lost" of 2026-12-29; the same order runs in
  `test_a_replaced_raid1_disk_keeps_the_mount_folder`).
- [x] The commands are the ones of the README; a text and the README that differ
  are a finding of the review (compared line by line with "One Disk of a RAID1
  Is Missing" and "A New Passphrase", 2026-12-29).

### Key lost

- [x] The skill asks which key is lost and names what still opens the disk:
  - an SSH key: the passphrase at the device itself; then `lim-boot-update`
    puts in a new key with `--authorized-key`,
  - the key host: the passphrase, by `lim-unlock` or at the device; then
    `--remove-tang-unlock` takes the old binding out,
  - the passphrase, while the disk still opens by a key file: that key; with it
    a new passphrase is added before the next restart,
  - the passphrase, while only a key host opens the disk: the key host, at each
    start. It is reachable only then and lim has no way to add a passphrase with
    it, so the person copies the data while the device runs and sets it up again,
  - the passphrase and every other key: nothing; the disk can only be set up
    again (trial talks "Key lost" of 2026-12-29, all seven ends;
    `test_ssh_key_lost_e2e.py`, `test_key_host_lost_e2e.py`,
    `test_key_lost_e2e.py`).
- [x] The README has a step that adds a passphrase with `cryptsetup luksAddKey`,
  and the skill uses exactly that step (README "A New Passphrase", compared line
  by line with the skill; `test_key_lost_e2e.py` in `tests/e2e/storage/survive/`
  runs it on a test disk).
- [x] An old key is removed only after a new one has opened the disk once (read
  in the text: `luksRemoveKey` runs only after `open --test-passphrase` ended
  without an error; trial talks "Passphrase stolen" of 2026-12-29).
- [x] A key that somebody else may have found counts as stolen: the skill says
  so and names the replacement as the next step, also when everything works
  (trial talks with a stolen laptop, a stolen key host, a stolen note and a
  passphrase that a colleague saw, 2026-12-29).

### Tests

- Unit
  - [ ] n/a: the skills are texts and bring no code of their own.
- Integration
  - [x] The existing lint tests under `tests/lint/` cover the four new folders:
    every `lim --type` in a text is a command of lim, and every named skill
    exists (`tests/lint/test_skills.py`).
  - [x] Two trial talks per end of a path, one in German and one in English,
    with an agent that plays the person; the record of each talk names the end
    that was reached (held on 2026-12-29 for all 27 ends; the pull request that
    ticks this box sums them up).
- E2E
  - [x] The order of the steps for half a RAID1 is run as root on test disks, and
    the data is the same before and after
    (`test_a_replaced_raid1_disk_keeps_the_mount_folder` in
    `tests/e2e/storage/survive/test_missing_e2e.py`).
  - [x] The four cases of "Key lost" are run as root on a test disk: each named
    key opens it, and in the last case nothing does
    (`tests/e2e/image/flow/test_ssh_key_lost_e2e.py` for the SSH key,
    `test_key_host_lost_e2e.py` and `test_key_lost_e2e.py` in
    `tests/e2e/storage/survive/` for the others).
  - [ ] n/a for a real device and a real person: the operator's trial replaces
    it.
