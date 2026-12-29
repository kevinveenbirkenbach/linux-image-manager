# Changelog

## [4.3.0] - 2026-12-29

Added:

- Boot update: lim asks before the last way to unlock from afar goes away
- Image: lim asks again for keys that could not log in, and says why

Changed:

- Guided: Arch and Manjaro are brought fully up to date first
- Image, guided: an encrypted RetroPie is refused before anything is erased
- Image: a finished Arch disk is refused before anything changes
- Boot update: Tang can also go from a disk that never held dropbear
- Boot update: a file without a key fit for the unlock is refused at the start

Fixed:

- Guided: a step that fails while it sets up the login user ends the run
- Guided: an account of the system itself is no login user any more
- Boot update: an interrupted swap of once-readable keys asks for another run
- Umount: the message names both disks of a RAID1 that stays open

Upgrade notes:

- Scripts with *--remove-tang-unlock*: add *--auto-confirm*
- With *--auto-confirm*, take the first empty line out of the answers
- Scripts end now for an encrypted RetroPie and for keys unfit for the unlock

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world)

## [4.2.0] - 2026-12-28

Added:

- Agent skills: first steps, a device that does not start, a lost key or disk
- README: a step that adds a new passphrase and takes an old one out

Changed:

- Image: with an SSH key, SSH takes no password from any user any more
- Image: a new system that lim sets up needs an SSH key or a new password
- Image: lim says when it writes an image with the login of its maker
- Chroot: lim says that programs of the disk run as root on your machine

Fixed:

- Guided: password login over SSH is off on every system it sets up
- Encrypted image: lim gives Linux time to show both parts of the download
- Guided, image: lim refuses broken keys and, as SSH servers do, *ssh-dss*

Upgrade notes:

- Older devices: see that their SSH server refuses a login by password
- Scripts that write a new system without a key: give a new password twice
- Login by key plus password on a system you keep: it becomes key only

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world)

## [4.1.8] - 2026-12-28

Fixed:

- Boot update: a plugged-in disk needs every unlock part in its initramfs
- Watched boot files: lim names a file that a killed run left among them
- Remote update: a device name may be as long as its unlock record allows

Contributors:

- [poxiaopro](https://github.com/poxiaopro): boot update, remote update
- [Kevin Veen-Birkenbach](https://veen.world): review and repairs

## [4.1.7] - 2026-12-27

Fixed:

- Unlock record: lim says when it cannot set the owner of a saved record

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): unlock record, weekly image test

## [4.1.6] - 2026-12-27

Changed:

- Remote update: one run per device and home folder; *--check* may run beside

Fixed:

- Raspberry Pi OS: a build or remote update needs *crypttab* in the initramfs
- Boot update: a kill leaves *cmdline.txt*, *HOOKS* and unlock keys whole
- Guided image: old partition signatures of the disk are cleared
- Images: package installs and initramfs builds no longer get *TMPDIR*
- Disks: a line of *fstab* ends where *mount* ends it
- Disks: a key folder that exists keeps its rights
- Remote unlock: a key path you enter may not hold *${*; ssh would misread it

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): boot update, images, disks

## [4.1.5] - 2026-12-26

Changed:

- Boot update: the advice to replace old keys comes until they are replaced
- Boot update: *--check* calls *owner* and *group* in a boot entry outdated

Fixed:

- Boot update: a stop while it writes *fstab* leaves the old file whole
- Boot update: a comment behind a setting of *initramfs.conf* is understood

Upgrade notes:

- Boot files closed by 4.1.2 to 4.1.4: replace the old keys now, see README

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): boot update

## [4.1.4] - 2026-12-26

Fixed:

- Dialogues: writing an own image asks again when its name is too long
- Dialogues: a public key whose name is too long is asked again
- Dialogues: a public key that lim may not read is asked again
- Disks: *single-boot* and *raid1-boot* refuse more lines that format a disk
- Remote update: a rotation whose result got lost is not done a second time
- Remote unlock: a key in a folder with a percent sign in its name works
- Remote unlock: a saved key that is gone is named, ssh tries its usual ones

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): dialogues, disks, remote runs

## [4.1.3] - 2026-12-26

Changed:

- Boot update: *--check --remote* names keyslots bound twice to one server
- Options: an empty *--remote* or *--unlock-target* is refused at once

Fixed:

- Disks: a stop while the file system is made keeps the new volume
- Disks: a failure in a volume group names the disk that is still open
- Disks: lim locks a disk whose volume group Linux has only just started
- Disks: *mount* goes on when a key file lies on a disk with read errors
- Disks: *single* works on when the desktop opened the new disk first
- Images: lim waits for the partitions of an image it has just written
- Images: the finished image keeps its own name servers, also after a stop
- Images: an encrypted RetroPie or moOde fits into the memory of its board
- Raspberry Pi: the initramfs is switched on for every model
- Boot update: new host keys leave no old public halves behind
- Remote update and unlock: a key in a folder with a space in its name works
- Remote update and unlock: an onion address may end with a dot
- Remote update: no answer to the question about a reboot counts as no

Upgrade notes:

- *~/.ssh/config*: an old block with such a path stays until lim pins again

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): disks, images, remote runs

## [4.1.2] - 2026-12-26

Fixed:

- Boot update: only root can read the boot files, also on disks of old lims

Upgrade notes:

- Disks written before 3.0.0: run *boot-update* and restart the device
- Until that update *boot-update --check* calls such a disk outdated
- Then replace the old keys with the options that *boot-update* names

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): boot update, tests

## [4.1.1] - 2026-12-25

Fixed:

- Disks: *mount* tests a registered disk with its key file, not only its UUID
- Disks: one that the key file does not open is mounted with *nosuid,nodev*

Upgrade notes:

- Disks: a line without a key file in */etc/crypttab* gets *nosuid,nodev* too

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): disks, tests

## [4.1.0] - 2026-12-25

Changed:

- Scripts: lim ends with 1 when *guided*, *image*, *chroot* or *boot-update*
  leaves the disk mounted or unlocked
- Scripts: *boot-update --check* ends with 2 in that case
- Disks: *raid1-boot* asks about the old line of a disk that was replaced
- Remote update: the login must get a terminal, also when nobody watches
- Remote update: uses no open SSH connection and signs in up to six times
- Remote unlock: only the pinned key counts, whatever your SSH settings say
- Guided: shows address, unlock and login before it closes the disk

Fixed:

- Disks: *umount* closes empty disks and those with a volume group too
- Disks: a stop right after formatting keeps the new volume
- Disks: after *fdisk* lim waits for the new partitions, at most 30 seconds
- Images: a refused disk leaves no empty image folder behind
- Tamper check: works on a Debian 13 that has *sqv* but no *gpgv*
- Tang unlock: the tries come as often as configured
- Tang unlock: the passphrase prompt no longer waits for Tor
- Tang unlock: lim names the keyslot of an old server that stays
- Remote update: a silent device ends it after about 90 seconds
- Boot update: tells how to pin a device whose record it cannot tell
- Onion addresses: one typed in capitals goes through Tor too
- Export: links inside *~/.ssh* no longer change the files they point to

Upgrade notes:

- SSH: the computer that runs lim needs OpenSSH 8.5 or newer
- Remote update: without a terminal, a sudo rule must allow *env* too
- Tang unlock: bind the device again to give it the new boot scripts

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): disks, Tang unlock, SSH, tests

## [4.0.0] - 2026-12-24

Breaking:

- Scripts: lim asks other questions, in another order and number
- Scripts: passwords and new passphrases come from the pipe, each twice
- Scripts: lim ends where it would ask a terminal again, and hides the answer
- Remote unlock: ends with 1 when the device did not take the passphrase
- Chroot: ends with 0 whatever the last command in its shell returned

Changed:

- Dialogues: *guided* and *image* ask everything before they download or erase
- Dialogues: at a terminal a typing error is asked again
- Dialogues: lim asks for a new passphrase itself; the *YES* is gone
- Dialogues: a failure names the state of the disk and the next step
- Dialogues: a missing tool is named before a disk is touched
- Images: a system with several login users is refused
- Arch Linux ARM: the disk is no longer tied to the SD slot

Fixed:

- Guided: Arch Linux ARM is built to its end
- Guided: a Raspberry Pi 4 has its network driver at the start
- Arch Linux ARM: files in *mkinitcpio.conf.d* no longer drop the drivers
- Disks: *y* to the question about zeros no longer ends in an error
- Disks: *umount* closes a RAID1 made of partitions
- Images: a closed terminal no longer leaves the disk mounted and unlocked

Upgrade notes:

- Scripts: adapt the answers, see *Answers From a Script* in the README

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): dialogues, Arch Linux ARM, tests

## [3.3.0] - 2026-12-24

Added:

- Tang unlock: an encrypted device opens by itself while its server allows it
- Tang unlock: the way to the server is WireGuard or Tor
- Tamper check: a device with Tang unlock checks its boot files at each start
- Boot update: *--remote* updates a running device over SSH or Tor
- Restore: *--type restore* writes a backup image back to a device
- Profiles: *--type profiles* lists settings for Pi 4, Pi 5, mini PC and RAID1
- Skills: *make install-skills* lets an agent guide setup, unlock and rescue

Changed:

- Disks: names, folders and key files follow the disk, not its port
- Disks: a second *mount*, *umount* or boot registration changes nothing
- Disks: a cancelled run is undone, but contents it erased stay lost
- Disks: a missing disk no longer stops the start of the machine
- Disks: a disk that is not registered is mounted with *nosuid,nodev*
- Disks: lim needs Linux 5.15 and stops when the chosen disk was swapped
- Backup: needs the disk unmounted and never overwrites an image
- Images: every image has a SHA-256, a SHA-512 or a pinned signing key
- Images: *--catalog* works only with *--catalog-sha256*
- Images: TorBox is 0.5.5; Manjaro Architect and Manjaro GNOME 20 are gone
- Images: encrypted Raspberry Pi OS images are built faster

Fixed:

- Images: dead addresses of Android-x86, TorBox and Manjaro GNOME
- Images: a build stops when its boot files could not unlock the device
- Raspberry Pi OS: a board with 1 GB of memory can open its encrypted disk
- Boot update: a closed terminal, too, restores the old boot files
- Boot update: reads the *HOOKS* that mkinitcpio really uses
- Remote unlock: saved devices survive two lim runs at the same time
- Guided: asks before a build replaces the saved unlock of a hostname

Upgrade notes:

- Disks: run *single-boot* or *raid1-boot* once more for registered disks
- Images: pass the first word of *sha256sum PATH* to *--catalog-sha256*
- Boot update: delete the backup with its private keys after the next boot

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): Tang unlock, disks, images, CI

## [3.2.0] - 2026-12-15

Added:

- CLI: *lim boot-update* refreshes the boot side of an encrypted image offline
- Boot update: adds Tor unlock, replaces SSH unlock keys, rotates onion keys
- Boot update: backs up the boot files first and rolls back on any failure
- Boot update: *--check* reports changes from a read-only mount, no writes
- Boot update: the unlock record is bound to the disk's LUKS UUID

Fixed:

- Images: lim refuses what it cannot set up before it writes the device
- Images: *--type image* refuses encryption it cannot configure
- Images: the wizard refuses x86 Manjaro instead of failing after the write
- Cross builds: armv6 images (Pi 1, Zero) are no longer treated as armv7
- Cross builds: aarch64 hosts run 32-bit images natively only with AArch32
- CLI: output keeps its order when piped to a file or *tee*
- Tor unlock: only a full v3 onion address from the image reaches SSH config
- Wizard: its unlock record is bound to the disk's LUKS UUID from the start
- Wizard: a failed unlock record save pins nothing and names the repair

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): boot update, image checks, CI

## [3.1.1] - 2026-12-11

Fixed:

- Cross builds: a disabled qemu binfmt handler no longer counts as ready

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): cross build check, CI

## [3.1.0] - 2026-12-10

Added:

- CLI: *--catalog PATH* loads another image catalog with the same schema
- Tests: *make install-hooks* runs Quality and unit tests before commits
- Tests: end-to-end tests cover every lim command, also aarch64 and Tor

Changed:

- Images: moOde builds from its 64-bit r1037 image, only for 64-bit Pis
- Images: Manjaro GNOME and RetroPie downloads must match a SHA-256 pin

Fixed:

- Remote unlock over Tor: the boot onion service reaches dropbear again
- Cross builds: lim checks the emulator of the image's own architecture
- Images: a checksum failure names the cached file and how to retry

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): remote unlock, moOde, tests, CI

## [3.0.2] - 2026-12-06

Added:

- Tests: *make check* runs the Quality checks and the unit suite locally

Fixed:

- Updates: the bot raises the Arch signature floor only from a Pi image
- Updates: the GitHub token of the bot no longer sits in the git config
- CI: a release runs the tests once, no longer again for each tag

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): security fixes, CI, tests

## [3.0.1] - 2026-12-05

Fixed:

- Encrypted drive and RAID1: the fresh volume mounts in a private folder
- Encrypted drive and RAID1: a failed mount leaves no staging folder behind
- Remote unlock over Tor: the onion keygen uses a private temporary folder
- Updates: the bot raises a signature floor only for its own architecture
- Updates: an unreadable or foreign image stops the bot with a clear error
- Updates: the GitHub token of the bot reaches only the steps that need it

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): security fixes, CI

## [3.0.0] - 2026-12-05

Breaking:

- Python API: *lim.image.session.chroot_bash* is removed

Changed:

- Image setup: chroot steps run as argument lists and packaged scripts
- Image setup: passwords reach *chpasswd* on stdin, never in script text
- Guided setup: asks for a login password for sudo; SSH stays key-only
- Guided setup: root and the stock image passwords are locked
- Image setup: caches images in the home of your sudo user, no username prompt
- RetroFlag case: installs a pinned shutdown script and no longer reboots
- Password prompts: typed passwords are hidden
- Updates: a weekly bot refreshes image releases, digests and signatures
- Updates: the bot runs on the signed Ubuntu Python of the runner, no pip
- Updates: bot and Dependabot pull requests merge once the tests pass
- Tests: the QEMU unlock test builds the current Debian stable
- Manjaro GNOME 24 and 25: images are checked against their sha256
- Package: helpers moved to *lim/core*, *lim/image/acquire* and *security*
- Project: all Quality v1.5.0 checks pass; ruff is pinned in CI

Fixed:

- Image download: refuses an image whose pinned digest or signature fails
- Image download: asks before it uses an image without a trusted anchor
- Arch images: pinned key only; revoked, expired or old signatures fail
- Arch images: the signing key is refreshed over hkps on every download
- Arch images: a signature that embeds data instead of a detached one fails
- Chroot setup: image symlinks at */dev*, */proc* or */sys* are refused
- Image setup: symlinks and device nodes where lim writes are refused
- Remote unlock: only the pinned host key is accepted, also over a typed IP
- Boot partition: unlock keys and the initramfs are readable by root only
- LUKS keyfile and backups: created root-only (0600) before any write
- Device setup: refuses symlinks planted in *.ssh* or the image *fstab*
- Encrypted setup: asks for your SSH key before the device is written
- Arch and Manjaro images: shipped SSH host keys are replaced by fresh ones
- RetroFlag case: the script is copied, never run on the build machine
- Encrypted drive and RAID1: the volume root is private (0700) before mount
- Data import: only an exact encfs mount at *decrypted* counts as unlocked
- Root format: *mkfs* gets the force flag its filesystem expects
- Image setup: the working folder is private (mode 0700, random name)
- Debian remote unlock: warns when the boot clock cannot reach its floor
- Debian images: the system upgrade keeps changed config files, no prompt
- RetroFlag case: a missing *rc.local* stops with a clear error
- Tests: the QEMU build, boot and unlock e2e runs green in CI again

Upgrade notes:

- Python API: call *chroot_run* or *chroot_script* instead of *chroot_bash*

Contributors:

- [Kevin Veen-Birkenbach](https://veen.world): images, security, CI, Quality

## [2.4.0] - 2026-11-04

Added:

- Wizard: pins the dropbear host key in *~/.config/lim/known_hosts*
- Wizard: adds a pinned *boot.hostname* entry to *~/.ssh/config*

Fixed:

- Remote unlock: checks the initramfs host key; impostors get no passphrase
- Remote unlock: a confirmed host key is saved instead of asked every time
- Arch images: the dropbear key stays the same after the first kernel update

Upgrade notes:

- Remote unlock: targets saved before this release ask once for the key

## [2.3.0] - 2026-07-24

**✨ New**

- Guided setup wizard, now the default command: *lim* with no *--type* (or
  *lim --type guided*) asks everything up front (distribution, target device,
  hostname, login user + SSH key, password), then builds an encrypted,
  Tor-remote-unlockable image unattended.
- Debian / Raspberry Pi OS remote LUKS unlock. The initramfs unlock stack is
  now distro-agnostic behind an *InitramfsBackend* abstraction: *mkinitcpio*
  for Arch/Manjaro, *initramfs-tools* (cryptsetup-initramfs + dropbear-initramfs
  + a Tor onion) for Raspberry Pi OS / moode / RetroPie.
- Flash full disk images into LUKS. Distributions that ship a *.img* rather
  than a rootfs tarball (Raspberry Pi OS, moode, RetroPie, Manjaro ARM) are
  loop-mounted and their boot + root partitions copied into a fresh LUKS
  container. New Raspberry Pi OS catalog (*lite64* / *desktop64* / *lite32*).
- New *remote-unlock* command: reach a waiting initramfs over Tor (onion, via
  *torsocks*) or plain SSH (host/IP), running *cryptroot-unlock* or presenting
  the passphrase prompt. The wizard saves a target record under
  *~/.config/lim/unlocks* so *lim --type remote-unlock* offers it directly.
- Cross-architecture builds. Building a foreign-arch image (e.g. arm64
  Raspberry Pi OS on an x86 host) auto-installs *qemu-user-static* and registers
  binfmt, or aborts before the target is erased with per-distro instructions.
- RTC-less clock hardening. A clock floor (build epoch baked into the initramfs)
  plus a numeric *tor_ntp=* cmdline let the clock sync without DNS, so the Tor
  onion still publishes on boards without a real-time clock (which boot at 1970).
- Numbered selection menus for distribution and version prompts; typing the
  name still works.
- CI: a full Debian *build → boot → LUKS-unlock* QEMU end-to-end job runs on
  push (*make test-qemu-debian*).

**🐛 Fixes**

- Raspberry Pi OS Bookworm boots the encrypted image: the initramfs is placed on
  the *​/boot/firmware* FAT partition instead of the ext4 root, so cryptsetup is
  present at boot (no more *(initramfs)* emergency shell).
- Chroot package installs are robust cross-host: a Debian-safe *PATH* (so
  *update-initramfs* / *useradd* resolve) and *apt-get update* before install
  (stock images ship stale lists whose superseded *.deb* URLs 404).
- Stock-image *fstab* is normalized (the existing *​/* line is replaced, not
  duplicated) when copying a distro image into LUKS.
- Large copies show progress (*rsync --info=progress2*, *cp* fallback).

**💥 Breaking / behavior**

- *lim* with no *--type* now runs the guided wizard (previously *--type* was
  required).
- The long-deprecated *--extra* argument is removed.

## [2.2.0] - 2026-07-21

- Optional remote LUKS unlock via a Tor onion service in the initramfs.
  Encrypted image setups can bake *tor* into the initramfs (mkinitcpio hooks
  ordered *netconf tor dropbear encryptssh*), generate the v3 onion keys
  offline in the image chroot, and print the stable *.onion* address. Unlock
  with *torsocks ssh root@<onion-address>*. Useful behind NAT/CGNAT or a
  dynamic IP, where the direct *ssh root@<ip>* unlock cannot reach the host.
- End-to-end tests: a rootless one (*LIM_E2E_TOR=1*) that round-trips a
  passphrase through a real Tor onion service, and a full virtualized one
  (*LIM_E2E_QEMU=1*) that builds a LUKS image, boots it in QEMU, and unlocks
  the root over Tor. The offline onion keygen runs in CI; *make test-tor* /
  *make test-qemu* / *make test-all* run the opt-in stages.

## [2.1.0] - 2026-07-14

Initial PyPI release 🥳

## [2.0.0] - 2026-07-14

All bash scripts were ported to the *lim/* Python package with a unified CLI, a mocked test suite, and CI.

**💥 Breaking changes**

- *scripts/*.sh* removed. Use *lim --type <command>* instead.
- *--extra* is deprecated and ignored.
- Root commands re-execute themselves with sudo automatically.

**✨ New**

- New command types besides *image*, *single*, *raid1*, *backup* and
  *chroot*: *mount*, *umount*, *single-boot*, *raid1-boot*, *lock*,
  *unlock*, *import*, *export*.
- *distributions.yml* as single point of truth for the image catalog.
- 102 pytest tests with mocked system commands plus a max-250-lines
  architecture guard. Run with *make test*.
- Strict ruff linting, GitHub Actions CI, Dependabot, *Makefile* with
  *install* and *test* targets.

**🐛 Fixes over the bash version**

- Correct partition paths for *mmcblk* and *nvme* devices.
- *chown* targets the invoking user instead of root.
- sha512 checksums are verified; every pipeline stage is checked.
- fstab UUID seeding skips PARTUUID and LABEL based images.
- Pre-mounted images no longer get empty UUIDs in fstab and crypttab.
- Missing system tools abort with a clear message, not a traceback.

**📦 Dependencies**

- Python 3.10 or newer, PyYAML 6 or newer.
- System tools per command: *cryptsetup*, *fdisk*, *rsync*, *wget*,
  *gpg*, *encfs*, *pv*, *bsdtar*.

## [1.0.0] - 2026-07-14

Official Release 🥳

