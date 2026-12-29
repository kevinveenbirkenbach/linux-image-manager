TANG_NOTES = """\
Tang unlock (--type image, --type boot-update):
  --tang-url, --tang-transport, --tang-transport-config, --tang-adv and
  --tang-relay-url bind the root's LUKS keyslot to a Tang server through
  Clevis. The passphrase keyslot stays, so --type remote-unlock keeps
  working. --remove-tang-unlock (boot-update only) removes the binding, the
  transport and its keys; the tamper check stays.

Tamper check, what it detects:
  The image records the sha256 of every boot file in the encrypted root.
  After each unlock a unit compares them and reports a mismatch through the
  watcher channel. A package manager hook and every boot-update refresh the
  record, so a regular kernel or firmware update raises no report.

Tamper check, what it cannot detect:
  - The check runs after the unlock. A modified initramfs runs before it,
    with the unlocked root, and can disable the unit or its report; the check
    catches only tampering that does not also target it.
  - Firmware and bootloader stages run before the unlock and are never
    verified at that time.
  - An attacker who controls the running system can rewrite the record.
  - While a failed package transaction's record is left behind, a changed
    initramfs raises only a failed-update report until boot-update rebuilds it.
  - There is no TPM: protection of a stolen device rests on the Tang release
    window, not on this check. After a power cut Tang answers only through the
    relay on the site LAN. For a planned restart it answers only for some
    minutes after a request with root's watcher key, plus at most one grace
    period. Until the server confirms its latest transport config, both times
    are at least twice the longest retry interval it may still use.

--accept-boot-file PATH (boot-update only, repeatable):
  A hand edit of a boot file, such as config.txt or cmdline.txt, raises a
  tamper report. This flag takes over the hash of exactly the named files,
  prints each path with its old and new sha256 and records them in the unlock
  record. It runs only offline, with the device unlocked on the maintenance
  host; every other --type refuses it, and a path outside the boot partition
  is refused before any write. Every other
  mismatch still raises its report and stops the refresh. grubenv and
  loader/random-seed, which the system rewrites by design, are not checked,
  and the hash of cmdline.txt ignores the Raspberry Pi OS firstboot token
  init=/usr/lib/raspberrypi-sys-mods/firstboot, which the first boot removes.
  The marker file ssh may disappear, because that boot deletes it as well.
"""
