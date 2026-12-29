---
name: lim-boot-update
description: >
  Refresh the boot side (initramfs, dropbear, Tor unlock) of a lim-encrypted
  device without reflashing it, from its plugged-in disk or over SSH while it
  runs. Trigger on "Boot aktualisieren", "update the initramfs",
  "boot-update", or an outdated unlock setup.
---

Help the user update the boot side of one lim device. Steps 1 to 5 work on
its plugged-in disk; for a device that keeps running, read the last section
first.

1. Run the `lim-select-device` skill to identify the plugged-in disk.
2. Hand over the check first, for the user's own terminal:

   ```text
   lim --type boot-update --check
   ```

   It writes nothing and lists each boot file lim manages as current,
   changed or missing. Ask the user to show its output and explain it. When the
   user wants `--remove-tang-unlock`, add it here too: lim then says when Tang
   is the last way to unlock the disk from afar, or that it cannot read the
   initramfs here. In the second case treat Tang as the last way.
3. Only when the user confirms the update, hand over:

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

When lim stops with a tamper report, show it and ask whether the user changed
the named files. Add `--accept-boot-file PATH` (the path on the device, such
as `/boot/firmware/config.txt`) only for a file the user changed on purpose;
otherwise treat the disk as tampered with and stop. An initramfs named this way
may stay as it was only in a run without `--add-tor-unlock`,
`--authorized-key`, a rotation or a Tang option other than
`--remove-tang-unlock`.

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

The device must give that login a terminal over SSH, so `PermitTTY no` must not
apply to it. lim opens several connections and never uses one that is already
open, so a login with a password is asked for it each time; a key is better.
Without a terminal in front of lim, sudo there must need no password, and a
sudoers rule for `python3` alone is not enough: lim then starts it through
`env`.

There is no plan and no typed device name here, and lim refuses
`--unlock-target` and `--accept-boot-file` together with `--remote`. It checks
the host key pinned for that record and asks before it reboots the device.
When it refuses because no key is pinned, hand over the command it names, with
the disk plugged in. When the connection breaks during the update, hand over
the same command again before the device reboots.
