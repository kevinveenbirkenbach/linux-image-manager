# Linux Image Manager 🖥️🛠️

[![GitHub Sponsors](https://img.shields.io/badge/Sponsor-GitHub%20Sponsors-blue?logo=github)](https://github.com/sponsors/kevinveenbirkenbach) [![Patreon](https://img.shields.io/badge/Support-Patreon-orange?logo=patreon)](https://www.patreon.com/c/kevinveenbirkenbach) [![Buy Me a Coffee](https://img.shields.io/badge/Buy%20me%20a%20Coffee-Funding-yellow?logo=buymeacoffee)](https://buymeacoffee.com/kevinveenbirkenbach) [![PayPal](https://img.shields.io/badge/Donate-PayPal-blue?logo=paypal)](https://s.veen.world/paypaldonate)

[![License: GPL v3](https://img.shields.io/badge/License-GPL%20v3-blue.svg)](./LICENSE.txt) [![GitHub stars](https://img.shields.io/github/stars/kevinveenbirkenbach/linux-image-manager.svg?style=social)](https://github.com/kevinveenbirkenbach/linux-image-manager/stargazers)

Linux Image Manager (lim) is a Python tool for downloading, configuring, and managing Linux images. Whether you're setting up encrypted storage, configuring a virtual Btrfs RAID1, performing backups, or chrooting into an image, this tool makes Linux image administration simple and efficient. 🚀

## Features ✨

- **Image Download & Setup:** Automatically download, verify (checksum + GPG signature) and prepare Linux distributions.
- **Encrypted Storage:** Configure LUKS encryption for secure image management.
- **Tor Onion Unlock:** Optionally bake a Tor onion service into the initramfs so the dropbear LUKS unlock shell stays reachable behind NAT or dynamic IPs.
- **Virtual RAID1:** Easily set up virtual Btrfs RAID1 for data redundancy.
- **Backup & Restore:** Create image backups from devices using dd and write them back.
- **Chroot Environment:** Easily enter a chroot shell to maintain or modify Linux images.
- **Data Import/Export:** Sync personal data into an encfs-encrypted store and back.
- **Automated Procedures:** Simplify partitioning, formatting, mounting, and more.

## Installation 📦

Install Linux Image Manager quickly using [Kevin's Package Manager](https://github.com/kevinveenbirkenbach/package-manager) under the alias `lim`. Just run:

```bash
package-manager install lim
```

This command makes Linux Image Manager globally available as `lim` in your terminal. The `lim` alias points to the **main.py** entry point.

The only Python dependency is **PyYAML** (`>=6`), used to read the image catalog. The pip/wheel install pulls it in automatically; on the `package-manager`/symlink install path make sure it is present (`python-yaml` on Arch). The commands also call the usual system tools (`cryptsetup`, `fdisk`, `dd`, `rsync`, `wget`, `gpg`, `encfs`, `pv`, `bsdtar`, ...), so those need to be installed for the command you use.

Commands that erase a disk (`guided`, `image`, `single`, `raid1`, `restore`), `backup` and the offline `boot-update` need Linux 5.15 or newer: it gives every disk you plug in a new number, which is how `lim` notices that the disk you chose was unplugged or swapped before `lim` writes to it or while `lim` copies it.

## Usage ⚙️

`lim` provides a unified interface for all image and storage operations. Commands that need root privileges re-execute themselves with `sudo` automatically. The built-in `--help` option displays detailed usage information.

### Available Command Types

| `--type`      | Description                                                                 |
|---------------|-----------------------------------------------------------------------------|
| `guided`      | Turn a Raspberry Pi card into an encrypted device you can unlock from afar. Runs when you type `lim` alone. |
| `image`       | Download, verify and write a Linux image to a disk, incl. optional LUKS encryption and Raspberry Pi configuration. |
| `single`      | Encrypt one disk with LUKS and Btrfs; erases it.                            |
| `raid1`       | Encrypt two disks as one Btrfs RAID1; erases both.                          |
| `profiles`    | List the bundled hardware profiles (no root); `--type guided --profile NAME` starts from one. |
| `remote-unlock` | Unlock a saved device over SSH, directly or through Tor (no root).        |
| `boot-update` | Update the boot files of an encrypted disk; with `--remote` over SSH.       |
| `backup`      | Copy an unmounted disk to a new image file; never overwrites an image.      |
| `restore`     | Write an image file back to a disk; erases it.                              |
| `chroot`      | Mount an image and open a shell inside it.                                  |
| `mount`       | Unlock and mount an encrypted disk; run it for both disks of a RAID1.       |
| `umount`      | Unmount and lock an encrypted disk, for a RAID1 both.                       |
| `single-boot` | Open an encrypted disk at every start of this machine.                      |
| `raid1-boot`  | Open an encrypted RAID1 at every start of this machine.                     |
| `unlock`      | Open the encrypted data folder (encfs).                                     |
| `lock`        | Close the encrypted data folder (encfs).                                    |
| `import`      | Copy personal data from this machine into the data folder.                  |
| `export`      | Copy personal data from the data folder back to this machine.               |

### Command-Line Options

- **`--type`** *(optional)*: Choose the command to execute (see table above). Without it, `lim` starts `guided`.
- **`--auto-confirm`** *(optional)*: Start without the first question ("Press Enter to start"). Every later question stays, also the one that asks for the name of the disk. `guided` stops when the hostname has an unlock record already, and `boot-update --remove-tang-unlock` says without a question when it takes the last way to unlock the disk from afar.
- **`--profile NAME`** *(optional, `guided`)*: Start from a hardware profile; `lim --type profiles` lists them.
- **`--catalog PATH`** *(optional)*: Use another image catalog instead of the bundled `lim/distributions.yml` (same schema; it may also set `arch_download_url` and `keyserver`). Because that file decides download URLs, checksums and signing keys, it needs **`--catalog-sha256 DIGEST`**: `lim` refuses the file unless its sha256 equals the pinned digest (`sha256sum PATH`). The image flow tests use it to point `lim` at a local mirror and a throwaway signing key.
- **`--help`** *(optional)*: Display every flag, grouped by the command it belongs to.

### Answers From a Script

`lim` also takes its answers from a pipe, one line for each question. What `lim` does not ask for itself, such as the passphrase that `cryptsetup` or `ssh` asks for, comes after its answers in the same pipe. `chroot` and `boot-update` can ask after that passphrase whether to install `qemu-user-static`, and `boot-update --remove-tang-unlock` whether the last way to unlock from afar may go. `raid1-boot` can ask there whether a missing disk was the lost one of the RAID1. New versions can ask in another order, so read the dialogue once more after an update. Against scripts for older versions, this has changed:

- **`guided`** starts with "Continue? (y/N)"; there is no Enter before it. The empty line of an old script now means no, and `lim` ends without a change.
- **`boot-update --remove-tang-unlock`** asks once more when no initramfs of the disk holds dropbear, because Tang is then the last way to unlock it from afar. Without an answer in the pipe it ends with 1 and changes nothing; `--auto-confirm` skips the question. It also skips the Enter at the start, so take that empty line out of the answers.
- **`boot-update --authorized-key`** ends before it asks for a disk when the file holds no key that `image` would take for an encrypted disk. Take every `command=` out of the line, also `command="cryptroot-unlock"`: `lim` sends that command itself.
- **Yes and no**: `Y` and `yes` now mean yes too; before, only `y` did.
- **Where `lim` asks a terminal again**, such as after an unknown disk or `maybe` to a yes/no question, it ends with a failure when the answers come from a pipe. It does not show that answer, because it can be a password in the wrong line.
- **`remote-unlock`** takes the address of a saved device from a pipe only when it is an IP address, a name with a dot or the name of the device; an empty line means the saved address. Anything else can be the passphrase in the wrong line.
- **`image`** asks only what fits the image: whether to download it again only when it is on this machine already, and for a file system only when `lim` configures the system, after the question about writing.
- **`image`** without an SSH key needs a new login password, given twice, when it writes one that it sets up. The empty line of an old script now ends it before anything is written.
- **`image` and `guided`** ask again for a public key with which nobody could log in: one with an option value that the SSH server refuses, such as `from="laptop.lan"` instead of an address, or a port given by name, because only the device knows its names; one whose ECDSA point is damaged; and on RetroPie the key of a security stick and one with the option `no-touch-required` or `verify-required`, because its SSH server is older than OpenSSH 8.2. A space between two addresses in `from=` is named. For an encrypted disk they also ask again for a line that dropbear, the small SSH server at the start, cannot use: one with `from=`, one with `command=`, which runs instead of the command that `lim` sends for the unlock, and one with tabs or two spaces in a row.
- **`image` and `guided`** end when you want RetroPie encrypted, before anything is erased: its kernel starts without an initramfs, so nothing could ask for the passphrase. `image` also ends when you want a finished Arch disk encrypted that `lim` encrypted before, as soon as its root is open and before it changes anything; `lim --type boot-update` changes such a disk.
- **`guided`** brings an Arch or Manjaro system fully up to date before it installs the first package, so this build takes longer than before.
- **`guided`, `image`, `single` and `raid1`** ask for the new passphrase twice, before the work. The `YES` for `cryptsetup` is gone.
- **Passwords and new passphrases** come from the pipe like every other answer. Before, `lim` asked for the login password at the terminal when there was one.

`lim` ends with 0 when it did what you answered, also when you answered no and nothing was written. It ends with 1 after a failure, after a stop by Ctrl+C, `SIGTERM` or `SIGHUP`, when you do not type the name of the disk under the plan, and after a no to something it cannot go on without, such as an image without verification. It also ends with 1 when the work is done but the disk of `guided`, `image`, `chroot` or `boot-update` stays mounted or unlocked; the warnings name what to do. `boot-update --check` ends with 1 when the boot side needs an update and with 2 after a failure or a stop, also when the disk stays mounted or unlocked. `remote-unlock` ends with 0 only when the device took the passphrase. `chroot` ends with 0 whatever the last command in its shell returned, if the disk could be closed after it.

### Example Commands

```bash
# Display help
lim --help

# Set up an encrypted Raspberry Pi step by step
lim

# Execute the Linux image setup
lim --type image

# Encrypt one disk, without the start question
lim --type single --auto-confirm

# Set up an encrypted RAID1
lim --type raid1

# Back up a disk to an image file
lim --type backup

# Write that image back to a disk
lim --type restore

# Enter a chroot environment for a Linux image
lim --type chroot
```

## Encrypted Data Disks 💽

`single` and `raid1` set a disk up, `mount` and `umount` use it, `single-boot`
and `raid1-boot` mount it at every start. The mapper, the folder below
`/media` and the key file below `/etc/luks-keys` are named
`encrypteddrive-<UUID>` after the disk itself, so it does not matter which
port it is in or whether Linux calls it `sda` or `sdb` today.

- **A second run changes nothing**, with `mount`, `umount`, `single-boot` and
  `raid1-boot`. `single` and `raid1` refuse a disk that is already encrypted,
  `backup` refuses an image that exists. Only `restore` writes everything again.
- **A cancelled run is undone**, by `single`, `raid1`, `mount`, `single-boot`,
  `raid1-boot`, `backup` and `restore`. `lim` says "Everything this run changed
  is undone" or names what is left and the command for it. When you stop
  `single` or `raid1` once the file system is being made, the volume is kept:
  `lim --type mount` opens it. When `lim` cannot give the new volume to you, it
  is undone; when only the mount after that fails, it is kept. Only a power cut,
  `kill -9` or `Ctrl + \` gets past that. What `single`, `raid1` or `restore`
  has already erased stays lost. A cancelled `umount` is finished by the next
  one.
- **Registered with an older lim?** Run `single-boot` or `raid1-boot` once
  more. Names, folder and key file stay as they are; the lines in
  `/etc/crypttab` and `/etc/fstab` get the options that let the machine start
  without the disk.
- **A missing disk does not stop the start.** The machine waits up to 90
  seconds for it and then goes on. A service that writes to the disk would
  then write into the empty folder: give its unit `RequiresMountsFor=<folder>`
  with the folder that stands in `/etc/fstab`. For a RAID1 it carries the UUID
  of the file system, not that of a disk.
- **A disk without lines in `/etc/crypttab` and `/etc/fstab` is mounted with
  `nosuid,nodev`** on a folder of its own, so that a disk from another machine
  brings no programs with the rights of root. A disk with such lines gets
  `nosuid,nodev` on top of its options when the key file in `/etc/crypttab` does
  not open it or there is none, because another disk can carry the same UUID.
- **A line in `/etc/fstab` that names the label of a disk is not used**, because
  two disks can have the same label. `mount` warns, `single-boot` and
  `raid1-boot` stop; both print the `UUID=` to write there instead.

### One Disk of a RAID1 Is Missing

The machine starts without the volume. `lim --type mount` on the disk that is
left prints the command that shows the files,
`mount -o degraded /dev/mapper/<name> <folder>`. If the other disk was only
unplugged, plug it in instead. If it comes back after you wrote something
without it, unmount, mount both disks and let the older one catch up:

```bash
btrfs scrub start -B <folder>
btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft <folder>
```

Never mount each disk alone and write to both: they cannot be joined again.

To replace a lost disk, mount the one that is left with that command, then,
with `/dev/sdX` as the new disk:

```bash
cryptsetup luksFormat /dev/sdX
cryptsetup open /dev/sdX new
btrfs filesystem show <folder>
btrfs replace start -B <devid> /dev/mapper/new <folder>
btrfs balance start -dconvert=raid1,soft -mconvert=raid1,soft <folder>
lim --type raid1-boot
```

`luksFormat` erases the new disk. `show` names the devid of the missing disk, 1
or 2. In `raid1-boot`, choose the old and the new disk.

The folder keeps its name. If an older lim named the lost disk in `/etc/fstab`,
`raid1-boot` can ask whether it was a disk of this RAID1. After a yes it changes
that line to the UUID of the file system, keeps the folder, and prints the line
before and after. If it added a new line although the old line of this RAID1 is
still there, write the folder of the old line, its second word, into the new line
and remove the old line.

Only then remove the line of the lost disk from `/etc/crypttab` and its key file
from `/etc/luks-keys`: `raid1-boot` looks for the lost disk there. Keep the key
file when another line names it.

### A New Passphrase

A disk takes several passphrases and key files, and each opens it alone. Add a
new passphrase before you take an old one out. As root, with the partition or
disk that `lsblk -o NAME,SIZE,FSTYPE` shows as `crypto_LUKS` for `/dev/sdX1`:

```bash
cryptsetup luksAddKey /dev/sdX1 &&
cryptsetup open --test-passphrase /dev/sdX1 &&
cryptsetup luksRemoveKey /dev/sdX1
```

1. `luksAddKey` asks for the old passphrase, then twice for the new one.
2. `open --test-passphrase` tries a passphrase: type the new one. No message means
   that it opens the disk.
3. `luksRemoveKey` takes a passphrase out: type the old one, it stops working.

Each line runs only when the one before it succeeded. With `sudo`, put it in
front of each of the three lines.

If the passphrase is lost but `single-boot` or `raid1-boot` registered the disk
on this machine, the key file in its line of `/etc/crypttab` still opens it.
Then add the new passphrase with it and take nothing out:

```bash
cryptsetup luksAddKey --key-file <key file> /dev/sdX1 &&
cryptsetup open --test-passphrase /dev/sdX1
```

For a RAID1 do this on both disks. If only a Tang server still opens a device,
`lim` has no way to add a passphrase: copy the data while the device runs and
set it up again. An image that `backup` made before keeps the keys of that day:
the old passphrase still opens it, the new one does not.

### Backup and Restore

`backup` needs the disk unmounted and as much free space as the disk is
large. The image holds the disk as it is: an encrypted disk stays encrypted in
it and needs the passphrase it had on that day. A restored disk has the same
UUIDs as the original, so never plug both in at once. On a larger device
everything behind the image keeps its old content; `lim` says how much.

## Project Structure 🗂️

```
main.py               # entry point (the `lim` alias)
lim/
  cli.py              # argument parsing and command dispatch
  catalog.py          # read-only access to distributions.yml and pins.yml
  core/               # runner, device, LUKS bookkeeping, UI and errors
  storage/            # single drive and RAID1 encryption setups
  image/              # image setup, backup, chroot
  image/acquire/      # image selection, download, verification, transfer
  image/security/     # encryption, host key pinning, remote unlock
  image/initramfs/    # mkinitcpio and initramfs-tools Tor unlock backends
  data/               # encfs lock/unlock and data import/export
  distributions.yml   # single point of truth for the image catalog
  pins.yml            # upstream releases, digests and signature floors the update bot refreshes
  configuration/      # package collections used during image setup
tests/unit/           # unit tests (the system's own tools mocked)
tests/e2e/            # Tor onion unlock end-to-end tests (rootless + QEMU, opt-in)
tests/e2e/qemu/       # full virtualized build+boot+unlock harness
tests/lint/           # architecture guards (e.g. max file length)
tests/bot/            # tests of the scripts below .github/scripts
.github/scripts/      # update bot (refresh_pins.py), weekly look at every image address (check_sources.py), installs of the CI jobs (apt-install.sh), their look for free space (free-space.sh)
```

## Automatic Updates 🤖

- **Dependabot** bumps the GitHub Actions and the Python packages weekly, seven days after their release at the earliest: minor and patch versions together in one pull request, a new major version in one of its own. PyYAML is an open version range, so new releases need no bump.
- **refresh-pins** (`cron-refresh-pins.yml`, weekly) moves *lim/pins.yml* to the newest upstream release of moOde, RetroPie, Manjaro ARM and the RetroFlag shutdown script, with their sha256 digests, and raises the Arch Linux ARM signature floors after verifying the new signature.
- Nothing merges by itself: these pull requests wait for the maintainer like every other one.
- The sha256 pins guarantee that every user gets exactly the content upstream published. The RetroFlag script is only copied into the image, never run on the build host. Releases are cut by the maintainer after a security audit of the merged pins.
- CI runs the newest Python 3, and the QEMU test builds Debian *stable*; the runner image stays pinned.
- **check_sources.py** asks for every file `lim --type image` offers, without downloading an image, and ends red with one line per dead file. The first word says why: *refused* (the server answers with an error), *unreachable* (no usable answer), *untrusted* (a bad certificate) or *wrong* (a web page, a tiny file, another checksum at the publisher or a malformed address). Run it by hand with Python 3.11 or newer: `PYTHONPATH=. python3 .github/scripts/check_sources.py`.
- Still pinned by hand: TorBox, Android-x86, new Manjaro GNOME versions and Raspberry Pi OS. Every image of the list has a sha256 or a pinned signing key; a unit test holds that rule.

## Configuration & Customization 🔧

Customize your environment in the `lim/configuration/` folder:

- **General Packages:** Contains common packages for all setup scripts.
- **Server LUKS Packages:** Contains packages needed for setting up LUKS encryption on servers.
- **initcpio Hooks:** The mkinitcpio install/runtime hooks and torrc baked into images for the Tor onion unlock.

## Agent Skills and Hardware Profiles 🤖

`skills/` holds agent skills that walk you through lim's tasks, starting
with `lim-first-steps` when you have never used lim. `lim-not-starting`,
`lim-raid-half-lost` and `lim-key-lost` help when something went wrong. Link
them into
`~/.agents/skills` and `~/.claude/skills` with:

```bash
make install-skills
```

The skills read the hardware profiles through `lim --type profiles`; lim
still asks every question that writes to a device. To add a profile for new
hardware:

1. Add `lim/data/profiles/<name>.yml` with `architecture`,
   `partition_layout`, `command` (`guided`, `image`, `single` or `raid1`) and
   the `answers` a skill proposes.
2. For `guided` and `image`, also set `distribution` and `catalog`: the
   `table` (`arch_rpi_images`, `raspios_images` or `manjaro_gnome_releases`)
   and the `key` of an entry in `lim/distributions.yml`. `guided` needs a
   Raspberry Pi image, the only kind lim encrypts today, and any but RetroPie.
3. Run `make test-unit`: the profile tests load every profile against the
   catalog.

## Remote LUKS Unlock via Tor 🧅

When you answer yes to *"Should the system be remotely unlockable via a Tor
onion service?"* during an encrypted `lim --type image` setup, the image gets:

- `tor` and `busybox` installed, plus a custom `tor` mkinitcpio hook ordered
  between `netconf` and `dropbear`.
- A v3 onion service key generated **offline** inside the image chroot; the
  resulting `.onion` address is printed during the setup and stays stable
  across reboots and IP changes.
- An NTP clock sync in early userspace (boards like the Raspberry Pi have no
  RTC and would otherwise boot with a clock Tor rejects). Override the server
  with the kernel parameter `tor_ntp=<host>`.

After booting the device, unlock it from any machine with a running Tor
client:

```bash
torsocks ssh root@<onion-address>                          # Arch Linux ARM
torsocks ssh -t root@<onion-address> cryptroot-unlock      # Raspberry Pi OS
```

Type the LUKS passphrase when the device asks for it; the boot then goes on. Tor is an
additional path, useful behind NAT/CGNAT where no port forwarding is possible.
For a direct unlock, run `lim --type remote-unlock`, pick the saved device and type its
IP: ssh then checks the host key pinned at build time and refuses any other.
Only `guided` and `boot-update` save a device for `remote-unlock`, `image` does not.
The image's sshd host keys are generated at build time and kept at first boot,
so one image file flashed to two cards shares those keys; build one image per device.

**Security note:** the onion private key is stored in the initramfs on the
unencrypted boot partition. Anyone with physical access to the SD card can
read it and impersonate the onion service, so treat the address as
non-secret. Access control remains the SSH public key
(`/etc/dropbear/root_key`), exactly as with the direct unlock.

**Who can read the boot files:** on the running device only root can read the
initramfs and the boot partition. On a disk that `lim` wrote before 3.0.0 every
account there could. `lim --type boot-update` closes that and names the options
that replace the old keys, because those may be known. Restart the device first,
then run it again with these options. Until the old keys were replaced, every
later update names the options again, and so does `--check`. Releases 4.1.2 to
4.1.4 named them only in the run that closed the files. If one of them closed
yours, replace the keys now, because later runs cannot know it.

If somebody may have copied the old keys, replace them with the disk plugged in,
not with `--remote`. Over SSH `lim` recognises the device by a host key it saved
earlier, and on Arch that is one of the old keys: whoever holds a copy could pose
as the device and give you new keys of their own.

**Boot update trusts the image:** `lim --type boot-update` rebuilds the initramfs
inside the image, so it runs the image's own `update-initramfs` or
`mkinitcpio`, `dropbearkey` and package manager as root in a chroot on your
machine, with `/dev`, `/sys` and `/proc` bound in. Only update images you
built and control: a tampered image gets root on the machine that updates it.
The same goes for `lim --type chroot`, for `lim --type image` when you keep the
system that is already on the disk, and for `boot-update --check
--remove-tang-unlock`, which runs the image's own `lsinitramfs` or `lsinitcpio`.

**Boot update keeps a backup:** before its first write, `lim --type
boot-update` copies the old boot side with its private keys (onion key, SSH
host keys and Tang transport) to `~/.local/share/lim/boot-backups/` on your
machine or, with `--remote`, to `/var/backups/lim/boot/` on the device. Only
root can read it. Delete the backup once the device has booted.

**A result that does not arrive:** `lim --type boot-update --remote` reads the
result of the update from the terminal of the device. If it cannot trust what
arrived, it records nothing: run the same command again. After a rotation the
device keeps the result in `/var/lib/lim/boot-update-result.json`, so the next
run of the same command updates and checks as usual but makes no new keys a
second time. If ssh then refuses a new host key, run the command without
`--remote`, `--address` and `--remote-user` and with the disk plugged in: that
makes new keys and saves them.

## Tang Unlock and Tamper Check 🔐

`lim --type image` and `lim --type boot-update` bind the encrypted root to a
Tang server through Clevis with `--tang-url`, `--tang-transport`
(`wireguard` or `tor`), `--tang-transport-config`, `--tang-adv` and
`--tang-relay-url`. The binding gets its own LUKS keyslot, so your passphrase
keyslot and `lim --type remote-unlock` keep working.
`--remove-tang-unlock` (boot-update only) removes it together with the
transport and its keys; the tamper check stays. That also works on a disk whose
initramfs lost its dropbear before: there Tang is the last way to unlock from
afar, so lim says it and asks before the first change, and `--check
--remove-tang-unlock` only says it, when it can read the initramfs there.
Afterwards this disk opens only with the passphrase typed at the device
itself. The transport config is
private: lim refuses a file that group or others can read and deletes it after
a successful bind. Protection of a stolen device rests on the release window of
the watcher, not on the transport keys, which sit unencrypted in the initramfs.

The image also records the sha256 of every boot file and reports a mismatch
after each unlock. A kernel or firmware update of the package manager raises no
report. An edit by hand does, also one of `config.txt` or `cmdline.txt`: `lim
--type boot-update --accept-boot-file PATH`, with the disk plugged in, takes over
exactly the files you name, one flag for each.

**What the tamper check cannot do:** it runs after the unlock. A changed
initramfs runs before it, with the unlocked root, and can switch off the check
or its report, so the check catches only tampering that does not also target
it. After a failed package transaction a changed initramfs raises only a
failed-update report until `lim --type boot-update` rebuilds it. `lim --help`
lists every limit.

**What protects a stolen device:** the release window. After a power cut the
Tang server answers only through the relay in the network of the site. For a
planned restart it answers only for some minutes after a request that needs the
watcher key of root, and at most one grace period longer once it has answered.
Until the server confirms its latest transport config, both times are at least
twice the longest retry interval it may still use.

When a run of lim is killed while it writes a boot file, a half-written `.lim-…`
can stay beside it. The next `boot-update` then stops with a tamper report that
names this file: delete it on the boot partition and run `boot-update` again
before the device starts, because a device with the tamper check reports the
unknown file.

## Development & Tests 🧪

The unit suite mocks every tool that reads or changes the system, so it runs safely on any machine; a few tests start a small shell or Python script of their own in a temporary folder. The end-to-end tests run the real `lim` and are grouped by pytest markers, so local runs stay fast and CI runs everything except `make test-guided-arch` and `make test-guided-raspios`, which have a workflow of their own, on every pull request and every push to master:

| Target | Marker | Runs |
|---|---|---|
| `make test-unit` | none | unit tests only |
| `make test` | `e2e` | unit tests plus rootless, offline end-to-end tests (onion keygen, SSH host keys, their pinning and the SSH settings) |
| `make test-e2e-root` | `e2e_root` | storage, boot registration, backup and the image flow against loop devices; uses `sudo` and changes `/etc/crypttab`, `/etc/fstab` and `/etc/luks-keys` (see [below](#storage-tests-and-your-own-key-files)) |
| `make test-guided-arch`, `test-guided-raspios` | `e2e_root` and `e2e_net` | `lim --type guided` with today's image of Arch Linux ARM or Raspberry Pi OS Lite on a loop device of 16 GB, up to the finished disk; uses `sudo`, needs the internet and can take hours without an aarch64 machine |
| `make test-fuse` | `e2e_fuse` | the encrypted data folder (`import`, `lock`, `unlock`, `export`) |
| `make test-qemu`, `test-qemu-debian`, `test-qemu-tor`, `test-qemu-aarch64` | `e2e_vm` | build, boot and unlock an encrypted VM (see [tests/e2e/qemu/README.md](tests/e2e/qemu/README.md)) |
| `make test-qemu-missing-disk` | `e2e_vm` and `e2e_net` | start a Debian VM without one of its registered data disks |
| `make test-package-hooks` | `e2e_root` and `e2e_net` | a real APT and a real pacman transaction in a new Debian and a new Arch system, with the boot file hooks of lim; uses `sudo` and needs the internet |
| `make test-tor` | `e2e_net` | a passphrase over a live onion service |
| `make test-docker` | `e2e_docker` | pinned host keys against the keys dropbear serves on Arch and Debian |
| `make test-all` | all | everything your machine can run |
| Workflow [weekly-image](.github/workflows/cron-weekly-image.yml) | `e2e_root` and `e2e_net` | `make test-guided-arch` and `make test-guided-raspios` on an ARM runner of GitHub, every week, by hand and on a pull request that changes the workflow or the tests of the image builds; a red run names the step of `lim` that failed |

`make check` runs the [Quality](https://github.com/infinito-nexus/quality) checks CI runs (`make quality`, needs the `quality` CLI on your `PATH`) and then `make test`. `make install-hooks` enables the versioned git hooks: *pre-commit* runs `make quality test-unit`, *pre-push* runs `make test`. CI passes `--no-e2e-skips`, so an end-to-end test that would be skipped there fails instead.

### Storage tests and your own key files

`make test-e2e-root` lets lim work on the real `/etc/crypttab`, `/etc/fstab` and
`/etc/luks-keys`. Run it on a machine that you can throw away. The tests keep a
copy of all three beside the originals and rename it back at the end, so a run
that is killed leaves every key file in place. The next run then stops and names
the copies that are left, such as `/etc/.crypttab.lim-e2e-saved`.

They refuse to start when `/etc/luks-keys` already holds key files. To run them
there all the same:

```bash
make test-e2e-root PYTEST_FLAGS=--allow-key-files
```

### Tor unlock end-to-end test

`tests/e2e/test_tor_unlock_e2e.py` reproduces the operator-visible half of the
Tor decryption process **rootless**: no block devices, no `cryptsetup`, no
`chroot`. It generates the v3 onion keys offline (exactly as `lim.image.tor`
does inside the image), starts a real Tor onion service from a torrc mirroring
the baked-in one, then connects to the `.onion` address through Tor and
delivers a passphrase to a dropbear stand-in, asserting it arrives and the
endpoint "unlocks".

It needs the real `tor` binary and live Tor network access (onion bootstrap is
slow), so it carries the `e2e_net` marker and runs with:

```bash
make test-tor
```

The offline-only checks in that file (onion keygen, production-flag guard) run
without network as part of `make test`. The physical flashing half (`dd`,
`cryptsetup luksFormat`, `mount`, `chroot`, `mkinitcpio`) is covered by
`make test-e2e-root` and the QEMU targets.

### Full virtualized unlock (QEMU)

For the *whole* process (build an encrypted image, boot it, run the real
initramfs Tor+dropbear chain, and unlock it), [`tests/e2e/qemu/`](tests/e2e/qemu/README.md) drives a QEMU
virtual machine end to end and asserts the real system booted only after the
passphrase was delivered. It carries the `e2e_vm` marker (`make test-qemu` and
its variants) and needs QEMU, `cryptsetup`, `ssh` and, for the Arch build,
`pacstrap` or Docker; the Tor transport also needs `tor` and `ncat`. The build
stage needs root (ideally inside a throwaway VM to keep the host rootless). A private,
offline Tor network via [chutney](https://gitlab.torproject.org/tpo/core/chutney)
is supported. See [tests/e2e/qemu/README.md](tests/e2e/qemu/README.md).

The harness's pure logic runs in the normal suite
(`tests/e2e/vm/test_qemu_harness_unit.py`); it needs no QEMU, root, or network.

## License 📜

This project is licensed under the GNU General Public License Version 3. See the [LICENSE.txt](./LICENSE.txt) file for details.

## Contact & Support 💬

- **Author:** Kevin Veen-Birkenbach
- **Email:** [kevin@veen.world](mailto:kevin@veen.world)
- **Website:** [https://www.veen.world/](https://www.veen.world/)

Feel free to contribute, report issues, or get in touch. Happy Linux managing! 😊
