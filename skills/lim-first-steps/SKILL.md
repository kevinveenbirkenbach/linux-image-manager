---
name: lim-first-steps
description: >
  Explain in plain words what lim can do for a device and what it takes, for
  somebody who has never used it. Trigger on "was kann lim", "ich will meinen
  Raspberry Pi verschlüsseln", "wo fange ich an", "what is lim for", "how do I
  start", or a first question about a Pi, a mini-PC or data disks.
---

Find out what the person has and wants, say what lim does for it, then hand
over. Answer in the person's language. Ask one question at a time and wait
for the answer. Explain a technical word where it first appears, in half a
sentence, such as "encrypted: without the passphrase nobody can read the
disk". Never ask for a passphrase or a private key.

## 1. What do you have, and what do you want?

Ask first for the device, then for the aim. Then say what lim does for it and
what it does not do:

- **Raspberry Pi 4 or 5.** lim writes an encrypted system to its card or SSD. On
  each start the device waits for the passphrase, typed at the device or from
  afar. lim does not encrypt a system that is already on the card: it writes a
  new one.
- **Mini-PC with an Intel or AMD processor.** lim writes an installer to a USB
  stick, which the mini-PC then starts. It does not encrypt the mini-PC today.
  Say this first and ask whether a system without encryption is still wanted;
  if not, stop. The installer later erases the disk inside the mini-PC as well,
  so step 3 counts for that disk too.
- **Two disks for the same data.** lim turns them into one encrypted RAID1: both
  hold the same data, so one may break. It installs no system, and a RAID1 is
  no backup: what is deleted is gone on both.
- **One disk or stick for data.** lim encrypts it. It installs no system.

Another device: run `lim --type profiles`, which changes nothing and lists the
devices lim knows. When it is not among them, say "lim does not know this
device yet" and name how a profile is added:
<https://github.com/kevinveenbirkenbach/linux-image-manager#agent-skills-and-hardware-profiles->.
Stop there.

## 2. What is needed

- A computer with Linux on which lim is installed, and its administrator
  password.
- The card, stick or disks, and a way to plug them into that computer.
- For a Raspberry Pi: a network cable for the first start, and an SSH key, a
  pair of files that opens the device from afar. Ask whether a file such as
  `~/.ssh/id_ed25519.pub` exists. When it does not, hand over
  `ssh-keygen -t ed25519` for the person's own terminal.
- For everything but the mini-PC: a new passphrase that the person can find again
  in five years. When it is gone and no other key was set up before, nobody can
  open the disk, also not the makers of lim.

## 3. Before anything is erased

Say: "Every disk that is set up is erased, with everything on it." Name each of
them: both disks of a RAID1, and for a mini-PC the USB stick and the disk inside
it. Ask for one after the other whether something on it is still needed. When it
is, or when the person does not know, that copy comes first: open the folder of
the disk and copy the files to another place. Go on only when this is done for
every disk and the person has opened some of the copied files. `lim --type
backup` can also copy a whole disk that is not in use into an image file. It does
not replace the copied files, because nobody can simply open files in it.

## 4. Hand over

- One disk for data: hand over this command for the person's own terminal and
  say that lim shows a plan and wants the name of the disk typed twice before
  it writes. Run the `lim-select-device` skill first, so that the right name is
  known.

  ```text
  lim --type single
  ```

- Everything else: run the `lim-setup-device` skill.
