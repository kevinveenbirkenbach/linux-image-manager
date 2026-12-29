---
name: lim-boot-update
description: >
  Refresh the boot side (initramfs, dropbear, Tor unlock) of a lim-encrypted
  device without reflashing it, from its plugged-in disk or over SSH while it
  runs. Trigger on "Boot aktualisieren", "update the initramfs",
  "boot-update", or an outdated unlock setup.
---

Help the user update the boot side of one lim device. Steps 1 to 5 work on its
plugged-in disk; for a device that keeps running, read the last section first.
Ask for one thing at a time and wait for the answer. A message holds one
question mark at most. Explain a technical word where it first appears, in half
a sentence:

- The boot side is the small system that starts first and asks for the
  passphrase.
- The initramfs is the file that holds this small system.
- dropbear is the login in it, so that somebody can type the passphrase from
  another computer.
- Tor is a network that reaches the device from anywhere, and an `.onion` name
  is its address there.
- A host key is how the device proves who it is.
- An unlock record is the file in which lim keeps how to reach a device.
- The boot partition is the small part of the disk that holds the boot side.
- A private key is the secret half of a key; whoever has it can pass as its
  owner.
- SSH is the way to type commands on another device over the network.
- The terminal is the window for typed commands. "As root" means with the rights
  of the administrator: `sudo` stands in front of the command. Say so when you
  first write it. It never stands in front of `lim`, which asks for these rights
  itself.

1. Run the `lim-select-device` skill to identify the plugged-in disk.
2. Hand over the check first, for the user's own terminal:

   ```text
   lim --type boot-update --check
   ```

   It writes nothing and lists each boot file lim manages as current, changed or
   missing. Ask the user to show its output and explain it: changed means that
   the file is not the one this lim would write, because an older lim wrote it
   or because somebody changed it. For an initramfs it can also mean only that
   more people than the administrator may read it; the update corrects that.
   When the user wants `--remove-tang-unlock`, add it here too: lim then says
   when Tang is the last way to unlock the disk from afar, or that it cannot
   read the initramfs here. In the second case treat Tang as the last way.
3. Ask whether the user wants the update. This question is a message of its own
   and does not show the command yet. Only after a yes, hand over:

   ```text
   lim --type boot-update
   ```

   Add `--add-tor-unlock`, `--authorized-key PATH`, `--replace-authorized-keys`,
   `--remove-tang-unlock`, `--rotate-onion` or `--rotate-host-keys` only when
   the user asked for that change, and `--unlock-target NAME` only when lim
   could not tell which unlock record belongs to the disk. NAME is then a listed
   record the user knows to be this device's or, when it has none, the hostname
   lim offers. On Arch, lim also wants `--rotate-system-host-keys` for new host
   keys: an SSH client that knows the old key of the device then sees a host key
   mismatch, so ask first. lim prints the plan ('rewrites the boot partition')
   and asks for the typed device name; the user answers lim, not the chat. With
   `--remove-tang-unlock` lim asks once more when Tang is the last way to unlock
   the disk from afar: after a yes it opens only with the passphrase typed at
   the device itself, after a no nothing is changed.
4. Report lim's result. After a rotated onion address or host key, say that
   the unlock record was updated only when lim printed `Saved unlock target`
   and `Pinned the initramfs host key`. That also holds when lim then ends with
   the error that ssh failed but the update is complete and saved here. When lim
   says that the boot side is updated but saving the record or the pin failed,
   the device already has the new address or keys and this machine does not
   know them. Before the device boots again, the user fixes the cause lim
   names and runs the same command once more. With `--remote` lim then keeps
   the keys the device already made, if it still has them; on a plugged-in disk
   it rotates again. Either way it saves and pins the result. When ssh refuses
   a running device because of its new host key, that run needs the disk
   plugged in, without `--remote`.
5. Once the device has booted, tell the user to delete the backup folder lim
   named (as root, on the device after a `--remote` run): it holds the private
   keys of the old boot side.

When lim stops with a tamper report, show it. A file whose name begins with
`.lim-` can be left from a run that was killed. The report then names it and the
way out, but lim cannot know whether that is what happened. So ask: "Was a run
of lim on this disk cut off, for example because the computer went off or the
window was closed?" Only after a yes the user deletes the named file on the boot
partition and runs the command again, before the device starts. After a no or an
"I don't know" delete nothing and treat the disk as tampered with, see below.
For every file that the report does not name this way, also when it begins with
`.lim-`, ask whether the user changed it. Add
`--accept-boot-file PATH` (the path on the device, such as
`/boot/firmware/config.txt`) only for a file the user changed on purpose;
otherwise treat the disk as tampered with: nobody types the passphrase into that
device any more, the user copies the files, see "Files of a tampered disk" in the
`lim-not-starting` skill, and the device is set up again
through the `lim-setup-device` skill, with a new passphrase. An initramfs named
this way may stay as it was only in a run without `--add-tor-unlock`,
`--authorized-key`, a rotation or an option for Tang, the program of a key host,
other than `--remove-tang-unlock`.

## Running device

Instead of step 1, ask for the record name (a file in
`~/.config/lim/unlocks/`, without its `.json`), a login with sudo on the
device, and the address the running system answers on. The record's onion
address is not that one: it answers only before the unlock. Then follow steps
2 to 5 with this command, first with `--check`, after the user's confirmation
without it:

```text
lim --type boot-update --remote NAME --address HOST --remote-user USER --check
```

The device must give that login a terminal over SSH, so `PermitTTY no`, a line
in the settings of its SSH server, must not apply to it. lim opens several
connections and never uses one that is already open, so a login with a password
is asked for it each time; a key is better. Without a terminal in front of lim,
sudo there must need no password, and a rule for `python3` alone in its sudoers
file, the list of who may use sudo, is not enough: lim then starts it through
`env`.

There is no plan and no typed device name here, and lim refuses
`--accept-boot-file` and `--remove-tang-unlock` together with `--remote`: for
these the disk has to be plugged in, see steps 1 to 5. Leave `--unlock-target`
out, because NAME already names the record. lim checks the host key pinned for
that record and asks before it reboots the device. When it refuses because no
key is pinned, hand over the command it names, with the disk plugged in. When
the connection breaks during the update, hand over the same command again before
the device reboots.
