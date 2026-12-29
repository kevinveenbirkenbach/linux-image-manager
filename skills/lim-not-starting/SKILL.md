---
name: lim-not-starting
description: >
  Find the step at which a device made with lim stops starting, by questions
  that need no terminal, and name the one thing to do next. Trigger on "mein
  Pi startet nicht", "Gerät geht nicht an", "Bildschirm bleibt schwarz", "ich
  komme nicht mehr drauf", "my Pi does not start", "device is not reachable",
  or a support message about a device that does not come up.
---

Find the place at which the start stops. Answer in the person's language. Ask
for one thing at a time and wait for the answer. A message holds one question
mark at most: "Is a light on, and does it flicker?" are two questions. The
person may be reading a message from support, far away from any terminal, the
window for typed commands. Begin with what can be seen: light, screen, router.
Explain a technical word where it first appears, in half a sentence. Never ask
for a passphrase (the long password that opens the encrypted disk), a private
key (the secret file that opens the device from afar) or the content of an
unlock record (the file in which lim keeps how to reach a device). These rules
stay in force in every skill you go on to.

The `lim-boot-update` skill looks after the boot files, which the device needs
for the first moments of its start; the `lim-rescue` skill repairs the system on
the disk from another computer. Say this when you go on to one of them, and ask
first whether the data exists in another place. When it does not, the copy comes
before the check and before the repair: `lim --type backup` copies the whole
disk into one file.

## 1. Did anything change?

Ask what was done last: an update, a new cable, a move to another place,
another card, or nothing. Keep the answer for the end you reach.

## 2. Light

Ask whether a light on the device is on. No light at all: end **A**.

When one is on, ask whether a light flickers without a pattern in the first
minute after plugging it in.

- None flickers, or one repeats the same pattern: end **A**.
- One flickers without a pattern: the device reads its card or disk. Go on.

## 3. Screen

Ask whether there is a screen for the device. Without one go to step 4. With
one, let the person plug it in before the device is switched on. Then ask what
the last line on it says.

- It asks for a passphrase or says that the disk has to be unlocked: end
  **B**.
- It says that no key fits, or it asks again and again: end **C**.
- It asks for a login: the device has started. Go to step 4.
- It stops at another message, or stays black although the light flickers: when
  the last change was an update, run the `lim-boot-update` skill first, which
  only checks at the beginning. Otherwise the fault lies before the passphrase
  or after it, and the disk has to go into another computer. Run the
  `lim-rescue` skill.

## 4. Network

Ask whether the list of devices in the router names the device. That list is
on the page of the router, often under "home network".

- It is there, and the screen asked for a login: end **E**.
- It is there, and there is no screen: ask whether somebody typed the passphrase
  since the device was switched on. It was taken: end **E**. Nobody typed it:
  ask whether a key host, a second machine, opens this device by itself. When it
  did so this time: end **E**, otherwise end **B**. A refused login alone does
  not show that the disk is open.
- It is not there, and the screen asked for a login: end **D**.
- It is not there, and there is no screen: ask for the network cable to be
  plugged in at both ends, wait three minutes and look again. Still not there:
  the start stops before the network. Run the `lim-rescue` skill.

## The five ends

Name exactly one end and the one next step.

**A. No power, or no boot files.** Ask for the original power supply and cable
and for the card or disk to be taken out and put in again. When that changes
nothing, the device finds nothing to start from: run the `lim-boot-update`
skill on the plugged-in disk, which first only checks the boot files.

**B. It waits for the passphrase.** The person types it at the device, or from
afar through the `lim-unlock` skill. Then ask whether a key host, a second
machine, normally opens this device by itself. Without one all is as it should
be: an encrypted device waits after each start. With one, check whether the key
host is switched on and online. Only when it is gone for good or stolen, run the
`lim-key-lost` skill.

**C. The passphrase is refused.** Ask one after the other:

1. "Is Caps Lock on?"
2. "Is it the passphrase of this device?"
3. "Does it open when you type z for every y, and y for every z?" An English
   layout swaps the two on a German keyboard, and other signs can stand in other
   places too. Never ask which signs are in the passphrase.

Then try it from another computer through the `lim-unlock` skill. When it is
still refused, run the `lim-key-lost` skill.

**D. It starts, but is not in the network.** The encryption is not the cause.
Ask for another cable and another socket at the router, then look into the
router again. When that changes nothing, somebody logs in at the device itself
and looks at its network settings.

**E. It has started, and only the login fails.** The disk is open and the data
is there. Check the name of the login and whether the SSH key is the one that
was given during the set-up. When that key lies on another computer, log in from
there. When it is gone, run the `lim-key-lost` skill.

## Stop: the host key does not match

When the program that connects says that the host key does not match or has
changed, type no passphrase and do not get rid of the warning. The host key is
how a device proves who it is, so another machine may be answering. Ask one after
the other:

1. Was the device just switched on or restarted, or was the power gone? While it
   waits for its passphrase it can answer with another key than later, and a
   plain `ssh` warns. Unlock it only through the `lim-unlock` skill: lim
   compares the key with the one it saved. When lim reports a mismatch as well,
   go on with 2.
2. Was the device set up again, or were its keys replaced on purpose, since the
   last login? Then the warning is right and harmless. Whoever set it up or
   replaced the keys also saves the new key on this computer; until then the
   passphrase is typed at the device itself.
3. Neither: stop. Nobody logs in or unlocks over the network until this is
   explained. Which machine does the router show for the address that was used?
   - Another one: that explains the warning. Take the address that the router
     shows for the device itself.
   - The device itself: treat it as tampered with. Nobody types the passphrase
     into it any more. The disk is looked at in another computer, after the
     copy: run the `lim-boot-update` skill, only its check of the boot files and
     not the update. The check settles nothing: a file is also shown as changed
     when an older lim wrote it or when more people than the administrator may
     read it, and files that are all current do not rule it out. Whatever it
     shows, get the files out, see "Files of a tampered disk", and set the
     device up again through the `lim-setup-device` skill, with a new
     passphrase.
   - Nobody can tell: ask whoever looks after the network, and type no
     passphrase until then.

## Files of a tampered disk

Whoever changed the system could have changed its programs too, so nothing on
this disk is started: no `lim --type chroot` and not the `lim-rescue` skill,
both run its programs with all rights on this computer. The files are only read.
Ask for `lsblk -o NAME,SIZE,FSTYPE,TYPE`; `<partition>` is the part of this disk
with `crypto_LUKS`, the encrypted one. In the person's own terminal, as root,
which means with `sudo` in front:

```bash
cryptsetup open --readonly <partition> tampered
cryptsetup status tampered
blkid -o value -s TYPE /dev/mapper/tampered
```

Hand these lines over one at a time and look at each answer first. After an
error, stop: hand over no further line before its cause is found. The first line
asks for the passphrase. When it says that `tampered` exists already, another
disk may be open under that name: use a new name in every line. The second line
must show `<partition>` after `device:` and `read/write` must not stand after
`mode:`. The third line names the file system, which decides `<options>`:
`ro,noload` for `ext4`, `ro,nologreplay` for `btrfs`. For any other answer, stop
and ask for help. Then, again one at a time:

```bash
mkdir /mnt/tampered
mount -o <options>,nosuid,nodev,noexec /dev/mapper/tampered /mnt/tampered
```

So nothing is written to the disk, not even the changes that were still waiting
when the device lost its power. Say that files saved just before that can
therefore be missing or damaged. The person copies pictures, documents and other
files of their own from `/mnt/tampered` to another disk, no programs and no
settings. Then ask: "Do the copied files open there, the newest ones too?" After
a no, nothing on this disk is erased and the device is not set up on it: ask for
help first. After a yes, close the disk:

```bash
umount /mnt/tampered
cryptsetup close tampered
```
