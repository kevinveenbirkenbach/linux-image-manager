# Stand-in of Raspberry Pi OS

`source/_raspios.py` builds a disk image of about 1 MB from these folders. It lays the files out as
Raspberry Pi OS (Debian 13, trixie) does, so that lim can work on it without the internet:

- `boot/`: the vfat partition, mounted at `/boot/firmware`.
- `system/`: files of `/etc` that belong to no package, or that somebody changed after installing.
- `installed/`: the packages the image ships, one folder each, with their files at the real paths.
- `archive/`: the packages apt can fetch. apt knows them only after `apt-get update`.

`DEBIAN/` holds what dpkg reads from a real package: `control`, `conffiles`, `postinst` and
`triggers`.

The programs end in `.sh` here, so that every check of shell files reads them. The image gets them
without that ending.

## The programs and the rules they keep

A program refuses an option it does not know. The rules below come from the page and the source
named, and from runs of the real program in that version.

| Program | Real version, page and source read | Rules kept |
| --- | --- | --- |
| `apt-get` | apt 3.0.4, `apt-get(8)`, `apt.conf(5)`, `dpkg(1)` | An unknown package ends with 100. `update` ends with 0 even when no server answers, and then no list exists. More packages than named need `-y` or an answer. A configuration file that was changed here needs `--force-confdef`, `--force-confold` or `--force-confnew`; else dpkg fails at the prompt. dpkg ends with 2 at a `--force` it does not know. `DPkg::Path` is the `PATH` of the package scripts. Dependencies come first, triggers last. A package orders an initramfs in its `triggers` too, not only in its script. |
| `dpkg-query` | dpkg 1.22, `dpkg-query(1)` | `installed` and 0, or a message and 1. |
| `update-initramfs` | initramfs-tools 0.148.4, `update-initramfs(8)` and the script | `-c -k all` builds for every kernel. `-u -k all` builds only where an initramfs exists, the newest first. `-u` alone builds one. Called with `-u` by a package script, it waits for the trigger. `update_initramfs=no` skips and ends with 0. A failed build removes its `.new` file, keeps the old one and passes the exit code on. `post-update.d` runs after each build. |
| `mkinitramfs` | initramfs-tools 0.148.4, `mkinitramfs(8)`, `initramfs-tools(7)` and the script | `UMASK` of `initramfs.conf` sets the mode of the result. Executable hooks of `/usr/share` and then `/etc` run, first with `prereqs`; one that fails ends the build. Scripts are copied from both places. `MODULES=dep` needs `/sys`, `/proc` and `/dev`. The result is a real cpio archive. |
| `lsinitramfs` | initramfs-tools 0.148.4, `lsinitramfs(8)` and the script | Lists the archive, with `-l` in the columns of `ls -l`: rights, links, owner, group, size. A missing file ends with 1, no argument with 2. |
| `hook-functions` | initramfs-tools 0.148.4, `initramfs-tools(7)` and the file | `copy_exec` ends with 1 without the file, follows the merged `/usr`, and keeps a file that is there and ends with 0. |
| hooks `cryptroot`, `dropbear` | cryptsetup-initramfs 2:2.7.5-2, `crypttab(5)`; dropbear-initramfs 2025.89-1; both hooks | `cryptroot` copies the entries with the option `initramfs` and the one mounted at `/`. `dropbear` only warns about keys that are missing or invalid. Its package makes host keys only where there is none. |
| `z50-raspi-firmware` | raspi-firmware 1:1.20260915, the script | Copies the newest initramfs of a kernel flavour to the boot partition. |
| `dropbearkey` | dropbear-bin 2025.89-1, `dropbearkey(1)`, `src/ed25519.c` | Never overwrites a key (1). A `.pub` file that exists stays as it is, with a message and 0. `-y` prints the public part, or ends with 255 without a key. An unknown type ends with 1. A key file starts with its public part; one for Ed25519 ends with it. |
| `ssh-keygen` | openssh-client 1:10.0p1-7, `ssh-keygen(1)` | `-A` makes the missing host keys, keeps the others and ends with 0. |
| `tor` | tor 0.4.9.15, `tor(1)` | Runs until it is stopped. Refuses an unknown option, a missing configuration file, a service without a port and a service folder that others may read. Keeps the address when the keys exist. |
| `usermod`, `groupmod`, `useradd`, `userdel`, `chpasswd` | passwd 1:4.17.4, the page of each | Their exit codes for an unknown or existing name and an existing home. `usermod -l` leaves home and group. An empty password is refused. |
| `systemctl` | systemd 257.13, `systemctl(1)` | `mask` links the unit to `/dev/null`, also twice, and refuses a real file in its place. |
| `getent` | libc-bin 2.41, `getent(1)` | A name that is not found ends with 2. |

Every other program is an applet of the busybox of this machine.

## Where the text comes from

The scripts are written for these tests. They share with the real ones what the rules need: paths,
the names of functions and variables, and the short messages.

## What differs from the real image

- The packages hold only the files that lim or another stand-in reads. `cryptsetup`, `dropbear` and
  `cryptroot-unlock` are placeholders, because no test starts the system.
- The keys are no key pairs. Those of `ssh-keygen` are random text in the format of a public key, those
  of `dropbearkey` random bytes in the format of its key file.
- The real image ships an initramfs for both kernels and no SSH host keys. This one has an
  initramfs for one kernel only, and stock host keys, so that a test notices when lim leaves out
  the other kernel or keeps the keys.
- `resolv.conf` names `192.0.2.1`, an address that never answers (RFC 5737). `apt-get update`
  finds its server only after somebody replaced that entry.
- dpkg knows only the three `--force` options of the table; the real one has more.
- apt stops at every configuration file that was changed here, also when the package brings the old
  text again. The real one then keeps the file without a question.
- `mkinitramfs` runs the hooks by name, not by the order they ask for, and the hook `dropbear` knows
  keys of the types `ssh-rsa`, `ssh-ed25519` and `ecdsa-sha2-nistp256` without options only.
- `update-initramfs` waits two seconds before it builds, because vfat keeps times in steps of two
  seconds and lim compares them. The real build takes longer than that.
- The partitions start at 1 MiB, not at 8 MiB, and are small.
