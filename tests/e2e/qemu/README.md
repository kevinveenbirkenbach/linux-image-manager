# Virtualized end-to-end Tor unlock harness

This harness models the **entire** encrypted-image process in a virtual
machine: it builds a LUKS image carrying the real `lim` Tor-in-initramfs
artifacts, boots it in QEMU, lets the real `netconf → tor → dropbear →
encryptssh` chain run in early userspace, then unlocks the root over Tor and
proves the real system booted.

It complements the lightweight, always-rootless
[`test_tor_unlock_e2e.py`](../test_tor_unlock_e2e.py): that one round-trips a
passphrase through Tor against a dropbear *stand-in*; this one runs the real
dropbear, real cryptsetup, real mkinitcpio initramfs, and a real tor daemon in
a booted machine.

## Why a virtio machine and not an emulated Raspberry Pi

QEMU's `raspi3b`/`raspi4b` machines do not emulate the Pi's USB-gadget
Ethernet, exactly the network path the Pi images use in the initramfs
(`g_ether`/`smsc95xx`/`lan78xx`). Without early networking there is no Tor and
no unlock, so emulating the literal board is pointless here. Instead we
reproduce the same *software stack* (same HOOKS chain, same tor hook, same
torrc and onion keys) on a QEMU-friendly `virt`/`q35` machine with
`virtio-net`. The only deltas from a real Pi image are the NIC driver and, on
x86_64 cells, the CPU architecture. The aarch64 cell emulates the Pi 4's
`cortex-a72`.

## Cells

The module `test_qemu_unlock_e2e.py` runs one cell, selected by three knobs:

| Knob | Values | Default |
|---|---|---|
| `LIM_E2E_OS` | `arch` (mkinitcpio, the Raspberry Pi default), `debian` (initramfs-tools) | `arch` |
| `LIM_E2E_ARCH` | `x86_64`, `aarch64` | `x86_64` |
| `LIM_E2E_TRANSPORT` | `direct`, `tor` | `direct` |

Every cell carries the `e2e_vm` marker; the `tor` transport adds `e2e_net`.
A cell whose tools are missing is skipped with the missing tool names (CI runs
with `--no-e2e-skips`, so a skip fails there). The cells CI runs:

| Cell | Builder | Accel | Expected runtime |
|---|---|---|---|
| `debian` / `x86_64` / `direct` | host debootstrap | KVM | ~10 min |
| `arch` / `x86_64` / `direct` | `archlinux:latest` container | KVM | ~10 min |
| `debian` / `x86_64` / `tor` | host debootstrap | KVM | ~15 min |
| `debian` / `aarch64` / `direct` | host debootstrap + qemu-user-static | TCG | ~7-12 min |

## Stages

| Stage | File | Privilege |
|---|---|---|
| Build encrypted image (Arch) | `scripts/arch.sh` | **root** (loop, cryptsetup, chroot) |
| Arch build in a container | `scripts/arch-container.sh` | privileged Docker container |
| Build encrypted image (Debian) | `scripts/debian.sh` | **root** (debootstrap, loop, cryptsetup, chroot) |
| Tor network | `_tor_net.py` | rootless |
| Boot + unlock | `boot/_unlock.py` | rootless (QEMU user-mode net) |
| Orchestration | `_harness.py` | mixed (uses `sudo` for the build only) |
| Pure command builders | `_config.py`, `_builder.py`, `_timing.py` | none (unit-tested offline) |
| Shared build steps | `scripts/steps.sh` | sourced by both build scripts |

## Builders

- **host**: `_harness.py` runs the OS build script via
  `sudo -n --preserve-env=<build vars>` (sudo-rs ignores `-E`) and then
  `chown`s the artifacts back so rootless QEMU can read them. Build variables
  outside that list (`DEBIAN_SUITE`, `DEBIAN_MIRROR`) only take effect when the
  build script runs as root directly.
- **container**: an Arch cell on a host without `pacstrap` (Ubuntu CI) builds
  inside a privileged `archlinux:latest` container. The host's `/dev` is bind
  mounted so loop and device-mapper nodes appear, and the work and repository
  directories are mounted at their host paths so `image.env` stays valid. The
  build variables, the passphrase included, are passed by name (`--env NAME`),
  never on the command line. QEMU then boots the image on the host with KVM.
  Ubuntu's own `pacman`/`archlinux-keyring` packages lag the live Arch
  repositories, which is why the container is the builder there.

## Foreign architecture (aarch64 on x86_64)

For an architecture other than the host's, `scripts/debian.sh` first copies
`qemu-<arch>-static` into the empty rootfs, then runs one plain `debootstrap`:
debootstrap itself reads the package index natively, and every program of the
image (`dpkg`, the maintainer scripts, `update-initramfs`) runs through
binfmt_misc. It stops with a clear error when the emulator or its binfmt entry
is missing. Do not split this into `--foreign` and `--second-stage`: the second
stage then scans the whole package index emulated, once per pre-dependency. The
static emulator is removed again before the rootfs is copied into the LUKS
volume. QEMU boots the `virt` machine with a
`cortex-a72` under TCG, so `_timing.py` grants emulated boots a larger budget
(boot, SSH attempt and first-delivery delay) than KVM boots.

## When the passphrase is delivered

`boot/_endpoint.py` probes the unlock endpoint while the guest boots, and the
first delivery starts as soon as an SSH server greets. Without an answer it
starts after `initial_delivery_delay`, or when a probe that is still waiting on
Tor returns. On the live Tor network every probe and every delivery first asks
the host's Tor client for a new identity, because a client repeats no failed
onion lookup for 15 minutes. The Chutney network has no control socket here, so
its guests are not probed and their deliveries skip that request. The Tang tests
that hold the passphrase back on purpose are not probed either.

## Keeping the host rootless

Only the image build needs root (there is no rootless dm-crypt). To keep your
host unprivileged, run the whole harness **inside a throwaway VM** that has
`/dev/kvm`, and drive it from there. QEMU itself, the tor client and the unlock
are rootless: user-mode networking (`-netdev user`) needs no tap device, and a
Tor onion service needs no inbound port forward (its rendezvous is outbound
from both ends).

## Requirements

- `qemu-system-x86_64` (or `qemu-system-aarch64` for `LIM_E2E_ARCH=aarch64`)
- `ssh`, `ssh-keygen`, and `tor` (offline onion key generation in the build)
- Arch cell: `arch-install-scripts` (`pacstrap`, `arch-chroot`) and
  `cryptsetup`, **or** `docker` (container builder)
- Debian cells: `debootstrap`, `cryptsetup`, the Debian archive keyring at
  `/usr/share/keyrings/debian-archive-keyring.gpg` (package
  `debian-archive-keyring`; debootstrap refuses an unsigned mirror) and network
  access to a Debian mirror
- aarch64 Debian cell on x86_64: `qemu-user-static` with its binfmt_misc entry
- Tor transport: `ncat` (SOCKS5 ProxyCommand) and the public Tor network,
  **or** `chutney` for a private one
- `/dev/kvm` recommended (TCG works but is slow; aarch64-on-x86 is always TCG)

The Debian guest uses the initramfs-tools backend (cryptsetup-initramfs +
dropbear-initramfs), so the unlock SSH session runs `cryptroot-unlock` instead
of Arch's login-time encryptssh prompt.

## Unlock transport: direct vs Tor

`LIM_E2E_TRANSPORT` selects how the passphrase reaches the guest's dropbear:

- **direct**: QEMU forwards a host port to the guest's dropbear (`:22`) and the
  passphrase is delivered over a plain SSH. Deterministic; it verifies the whole
  LUKS-unlock stack (initramfs + dropbear + unlock + LUKS + boot).
- **tor**: the full onion path: the guest's initramfs tor publishes its
  single-hop onion service and the host reaches it through its own Tor client.
  The host client's bootstrap gets one retry: a stalled bootstrap is a network
  failure of the test host, not a `lim` failure, and the error says so. The
  guest side is never retried; if the onion stays unreachable the boot budget
  runs out and the failure shows the serial console, SSH and client HS logs.

## Real starts with a missing data disk

[`test_qemu_missing_disk_e2e.py`](../vm/test_qemu_missing_disk_e2e.py) needs no
unlock. `scripts/data-disks.sh` builds a Debian machine whose own disk is not
encrypted and copies the checked-out `lim` into it. In the running guest
`lim --type single`, `single-boot`, `raid1` and `raid1-boot` set up three data
disks. Then the guest starts once with all of them and once without each, and
the test asks its systemd whether it reached `multi-user.target`. The device
names shift with the missing disk, as they do on a real machine. Building needs
root, but neither a loop device nor device-mapper on the host.

## Running

```bash
# Arch (mkinitcpio), direct transport:
pytest -m e2e_vm tests/e2e/vm/test_qemu_unlock_e2e.py -v -s

# Debian (initramfs-tools) via debootstrap, direct transport:
LIM_E2E_OS=debian pytest -m e2e_vm tests/e2e/vm/test_qemu_unlock_e2e.py -v -s

# Full onion transport:
LIM_E2E_OS=debian LIM_E2E_TRANSPORT=tor pytest -m e2e_vm tests/e2e/vm/test_qemu_unlock_e2e.py -v -s

# Raspberry Pi architecture under emulation:
LIM_E2E_OS=debian LIM_E2E_ARCH=aarch64 pytest -m e2e_vm tests/e2e/vm/test_qemu_unlock_e2e.py -v -s

# Real starts without one of the registered data disks:
pytest -m e2e_vm tests/e2e/vm/test_qemu_missing_disk_e2e.py -v -s
```

`CHUTNEY_PATH` enables a private Tor network; unset, the public one is used.

## Determinism note (chutney)

For a fully private loop the **guest image** must trust the same authorities as
the host client. `ChutneyNetwork.test_network_conf()` distils the
`TestingTorNetwork`/`DirAuthority` lines (rewriting `127.0.0.1` to the QEMU
user-net host alias `10.0.2.2`) into a file, which the build scripts append to
the baked-in torrc via `TOR_TEST_NETWORK_CONF`. The offline onion key
generation is unaffected; it never touches the network either way.

## What runs without any of this

The pure logic (`_config.py`, `_builder.py`, `_timing.py`, the env parser, the
chutney torrc parsing, the Tor bootstrap retry) is covered by
[`test_qemu_harness_unit.py`](../vm/test_qemu_harness_unit.py) and
[`test_qemu_matrix_unit.py`](../vm/test_qemu_matrix_unit.py), which run in the
normal `pytest` suite with no QEMU, root, or network.
