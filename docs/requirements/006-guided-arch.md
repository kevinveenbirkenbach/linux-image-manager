# 006 - Guided Arch Linux ARM build that runs to its end

## User Story

Somebody wants Arch Linux ARM on a Raspberry Pi, encrypted and unlockable from
afar. They start `lim --type guided`, choose Arch, answer every question and
confirm that their disk may be erased. Then the build stops half way, because
pacman has no keys yet, and they are left with an erased disk.

As that person, I want the guided build to run to its end, so that my disk is
ready for the Pi, as an SD card and as a USB disk, and I can unlock it from
afar.

## Decisions (operator-confirmed 2026-12-24; do not re-litigate)

1. **One helper for pacman's keys**: `lim/packages.py` makes and
   fills pacman's keyring in the image, and both `lim --type guided` and
   `lim --type image` call it before the first package is installed. Rejected:
   a second copy of the two `pacman-key` calls in the wizard, because the two
   flows drifted apart exactly that way; the calls inside the encryption step,
   because `image` installs packages before it and would then run them twice;
   turning pacman's signature check off for the build, because it is the only
   check of the packages.
2. **lim's clean-up ends pacman's agent**: `pacman-key` starts a
   `gpg-agent` that stays in the image's root folder and keeps the disk busy.
   Before lim unmounts an image, it looks for processes that still run in it.
   If there are any, it asks `gpgconf` in the image to end the agent and waits
   up to 10 seconds for its end, also when a step failed. `gpgconf` itself gets
   10 seconds, and this step ignores Ctrl-C, because an agent that was not ended
   keeps the disk mounted and open. Without such a process lim starts no program
   of the image. Rejected: ending it only
   after the two key steps, because a package install or a user in
   `lim --type chroot` can start it again; a lazy unmount, because the
   encrypted disk stays open behind it and the user unplugs a disk that is
   still being written; ending every process of the image, because it can hit a
   process that somebody else started there.
3. **pacman downloads without its sandbox where that cannot work**:
   since version 7 pacman downloads as the user `alpm` in a sandbox of Landlock
   and seccomp. qemu emulates neither, and the kernel of Raspberry Pi OS is
   built without Landlock. On a PC and on such a Pi the first install stops with
   "Landlock is not supported by the kernel", after the disk was erased. lim
   passes `--disable-sandbox` when the image runs emulated, and
   `--disable-sandbox-filesystem` when `/sys/kernel/security/lsm` does not list
   Landlock, so a Pi keeps the user `alpm` and seccomp; pacman 7.0 and 7.1.0
   take only the first option and get that one. The help of 7.1.0 names both, so
   lim tries an option instead of reading the help. A pacman without the options
   gets none.
   lim says what it passes. The price under qemu: pacman downloads as root
   inside the image, as every pacman before version 7 did; it still checks the
   signature of every package. Rejected: only one half of the sandbox off under
   qemu, because each half stops the download there; the option in the image's
   `pacman.conf`, because the finished system would keep it; the option on every
   machine, because the sandbox works on an aarch64 machine with Landlock.
4. **Boot partition by UUID**: the transfer of the Arch image points
   the `/boot` line of `etc/fstab` to the UUID of the new boot partition, as
   the transfer of Raspberry Pi OS already does. The image itself names
   `/dev/mmcblk0p1`, which only an SD card has. Rejected: leaving the
   correction to `lim --type image`, because `guided` never runs that part.
5. **lim sets the whole HOOKS array**: lim finds the active array
   the way mkinitcpio does and replaces its content. The remote unlock needs
   the busybox hooks (`udev`, `netconf`, `dropbear`, `encryptssh`), whatever
   the image ships; Arch Linux ARM builds mkinitcpio 42 with the systemd hooks
   as its default. Rejected:
   searching for one exact line, because every change of Arch's default stops
   the build after the disk was erased; a list of known lines, because the next
   change stops it again.
6. **The Pi's network driver is named, not detected**: mkinitcpio's
   `autodetect` looks at the machine that builds, not at the Pi. In the kernel
   `linux-aarch64` the Ethernet driver of the Raspberry Pi 4 (`genet`, with
   `broadcom` for its port) is a module, so lim adds both to the modules it
   already names per board, marked as optional for a kernel that has them built
   in. Rejected: dropping `autodetect`, because the initramfs then carries the
   drivers of every board and every graphics card.
7. **The stand-in for pacman refuses as pacman does**: in the
   end-to-end tests `pacman` installs nothing before its keys exist, and
   `pacman-key --init` leaves an agent running. Rejected: a stand-in that
   accepts everything, because it hid this defect.
8. **The real download is a test of its own**: it carries the marker
   `e2e_net` and has its own make target, so that a normal test run stays
   offline. Rejected: running it in every workflow run, because a mirror that
   is down would turn an unrelated pull request red.

## Approach

```mermaid
flowchart TD
    subgraph P["🧭 0 · Preparation"]
        P1["📋 Write requirement 006"] --> P2{"✅ Operator approves?"}
        P2 -- "✏️ corrections" --> P1
    end
    P2 -- "🤖 yes" --> A1
    subgraph A["🔎 A · Reproduce"]
        A1["🧪 Let the pacman stand-in refuse without keys"]
        A1 --> A2["💽 Run guided on a loop device, offline"]
        A2 --> A3["🌐 Run guided with today's Arch Linux ARM image"]
        A3 --> A4["🗒️ Note every stop and every warning"]
    end
    A4 --> B1
    subgraph B["🛠️ B · Fix"]
        B1["🔑 One helper makes pacman's keys, clean-up ends their agent"]
        B1 --> BS["📥 pacman downloads without its sandbox where that cannot work"]
        BS --> B2["🧷 fstab names the boot partition by UUID"]
        B2 --> B3["🪝 lim sets the HOOKS array and names the Pi's network driver"]
        B3 --> BT{"🧪 Same runs end without an error?"}
        BT -- "🔴 no: next stop" --> B1
    end
    BT -- "🟢 yes" --> C1
    subgraph C["🔓 C · Prove"]
        C1["🧹 Nothing mounted, mapped or running"]
        C1 --> C2["📦 initramfs holds dropbear, tor, encryptssh and the key"]
        C2 --> C3["🆔 fstab, crypttab and command line name the new UUIDs"]
        C3 --> CF{"💬 Operator feedback?"}
        CF -- "✏️ changes" --> B1
    end
    CF -- "👍 fits" --> D1["🏁 Review, hand-over, trial on a real Pi"]
```

## Acceptance Criteria

### Build

- [x] `lim --type guided` with Arch Linux ARM for the Raspberry Pi 4 exits 0.
  After the wizard's last question nothing asks: since decision 5 of
  requirement 007 the wizard itself asks for the disk passphrase
  (`test_guided_arch_build_ends_with_a_disk_any_socket_can_boot`,
  `test_no_question_comes_after_the_last_one_and_the_work_is_done`).
- [x] The build prints `Saved unlock target` and `Pinned the initramfs host
  key`; the unlock record in the user's home names the LUKS UUID of the disk
  (`test_guided_arch_build_ends_with_a_disk_any_socket_can_boot`).
- [x] `pacman-key --init` and `pacman-key --populate archlinuxarm` run once per
  build, before the first `pacman -S`, in `guided` and in `image`.
- [x] `lim --type guided` updates the whole system of Arch and Manjaro with
  `pacman -Syyu` after the key steps and before it installs its first package,
  because Arch supports no system that is updated in part
  (`test_guided_updates_the_whole_pacman_system_before_the_first_install`).
- [x] `lim --type image` refuses to encrypt an Arch disk again that lim finished
  before, right after its root is mounted: no file of it is changed, and the
  message names `lim --type boot-update`
  (`test_it_is_refused_as_soon_as_its_root_is_mounted`).
- [x] pacman's signature check stays on: lim changes neither `SigLevel` in
  `etc/pacman.conf` nor passes a flag that skips the check (the same test
  compares the file, `test_pacman_keeps_its_sandbox_wherever_it_works` the
  whole call).
- [x] pacman gets an option against its sandbox only when the image runs emulated
  or the kernel has no Landlock, and the `etc/pacman.conf` of the finished disk
  does not change (`test_pacman_keeps_its_sandbox_wherever_it_works`,
  `test_guided_arch_build_ends_with_a_disk_any_socket_can_boot`).
- [x] After lim ends, also after a failed key step, no process has its root
  folder in lim's working folder, `/proc/self/mounts` lists no mount of it and
  `/dev/mapper` no mapping named `linux-image-manager-*`
  (`test_todays_image_becomes_an_unlockable_disk`,
  `test_a_failed_key_step_leaves_nothing_of_the_image_open`).

### Finished disk

- [x] `etc/fstab` names the boot partition by its new UUID, the root by its
  mapper, which carries the new LUKS UUID, and no `/dev/mmcblk0` device, so the
  same disk works in the SD slot and on USB
  (`test_guided_arch_build_ends_with_a_disk_any_socket_can_boot`).
- [x] `etc/crypttab` and the kernel command line, in `cmdline.txt` or in the
  compiled `boot.scr`, name the new LUKS UUID (the same test,
  `test_a_wrong_uuid_in_the_boot_script_is_refused`).
- [x] The initramfs holds `dropbear`, `tor`, the hooks `netconf`, `tor`,
  `dropbear` and `encryptssh`, and the user's public key as the authorized key
  (`test_the_finished_disk_passes`).
- [x] The initramfs holds the Ethernet driver of the Raspberry Pi 4, or the
  kernel has it built in, whatever machine built the image
  (`test_every_driver_listed_for_the_board_is_named_in_the_initramfs`,
  `test_todays_image_becomes_an_unlockable_disk`).
- [x] A HOOKS array other than the one lim knew, for example the systemd hooks,
  does not stop the build.

### Tests

- Unit
  - [x] The key helper runs both key steps in order for Arch and Manjaro and
    does nothing for a distribution with apt.
  - [x] For an install and for the system update, pacman gets the option of
    decision 3 when it runs emulated, on a kernel without Landlock and in
    version 7.0; it gets none on an aarch64 machine with Landlock, nor when it
    does not know the option.
  - [x] The clean-up waits for the end of the agent before the first unmount. It
    goes on when the agent does not end and when `gpgconf` hangs. A Ctrl-C stops
    neither lim nor `gpgconf`, and lim starts no program of an image in which
    nothing runs.
  - [x] The HOOKS array is replaced for the busybox default, the systemd
    default, a drop-in and an array with a parenthesis in a comment. An image
    without an array is refused, and so is an array that only bash can read.
  - [x] The transfer of the Arch image leaves the new UUID on the `/boot` line.
- Integration
  - [ ] n/a: the flow needs a block device, a mount and a chroot, so it is
    covered one level up with root.
- E2E
  - [x] `make test-e2e-root` drives `lim --type guided` with the scripted
    dialogue on a loop device, offline, against stand-ins that refuse as the
    real tools do; it fails when one of the decisions 1, 2, 4 and 5 is taken
    back (`test_guided_arch_e2e.py`).
  - [x] `make test-guided-arch` does the same with today's image and mirrors
    and carries the marker `e2e_net`; `make test`, `make test-e2e-root` and
    `make test-tor` do not run it (`test_guided_net_e2e.py`).
  - [ ] n/a for the boot on a real Raspberry Pi: CI has none; the operator's
    trial replaces it.
