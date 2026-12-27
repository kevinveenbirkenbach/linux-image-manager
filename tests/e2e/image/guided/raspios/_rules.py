from dataclasses import dataclass

from tests.e2e.image.source import _raspios as raspios

UNREACHABLE = {"etc/resolv.conf": "nameserver 192.0.2.1\n"}
REACHABLE = {"etc/resolv.conf": "nameserver 127.0.0.53\n"}
ALL_MODULES = {"etc/initramfs-tools/initramfs.conf": "MODULES=most\nCOMPRESS=gzip\nUMASK=0077\n"}
DISABLED = {"etc/initramfs-tools/update-initramfs.conf": "update_initramfs=no\n"}
V8, BCM2712 = (f"/boot/initrd.img-{kernel}" for kernel in raspios.KERNELS)
INSTALLED = "dpkg-query -W -f=${db:Status-Status}"
ONION_ONLY = "tor -f /etc/hostname --DisableNetwork 1 --HiddenServiceDir"
UNIT_LINK = f"/etc/systemd/system/{raspios.REGENERATE_UNIT}"
MASK = f"systemctl mask {raspios.REGENERATE_UNIT}"
SETTINGS = "/etc/default/raspberrypi-sys-mods"


@dataclass(frozen=True)
class Call:
    command: str
    code: int
    says: str


@dataclass(frozen=True)
class Scenario:
    calls: tuple[Call, ...]
    files: dict[str, str]


FAILING_HOOKS = {
    "a-failing-hook-ends-the-build-and-keeps-the-old-file": 0o755,
    "a-hook-that-is-not-executable-is-skipped": 0o644,
}
SCENARIOS = {
    "apt-get-knows-no-package-before-update": Scenario(
        (Call("apt-get install -y tor", 100, "Unable to locate package tor"),), REACHABLE
    ),
    "apt-get-update-without-a-server-ends-with-0": Scenario(
        (
            Call("apt-get update", 0, "Some index files failed to download"),
            Call("apt-get install -y tor", 100, "Unable to locate package tor"),
        ),
        UNREACHABLE,
    ),
    "apt-get-asks-before-it-installs-more-than-named": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call("apt-get install dropbear-initramfs", 1, "Abort."),
            Call(f"{INSTALLED} tor", 1, "no packages found matching tor"),
            Call("apt-get install busybox", 0, "Setting up busybox"),
            Call(f"{INSTALLED} busybox", 0, "installed"),
            Call("apt-get install -y busybox", 0, "busybox is already the newest version"),
        ),
        REACHABLE | ALL_MODULES,
    ),
    "apt-get-needs-an-answer-for-a-changed-configuration-file": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call("apt-get -y upgrade", 100, "end of file on stdin at conffile prompt"),
        ),
        REACHABLE,
    ),
    "apt-get-keeps-a-changed-configuration-file-when-told": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call("apt-get -y -o Dpkg::Options::=--force-confold upgrade", 0, "Setting up"),
            Call(f"cat {SETTINGS}", 0, "HANDLE_USB=local"),
        ),
        REACHABLE | ALL_MODULES,
    ),
    "dpkg-refuses-an-unknown-force-option": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call(
                "apt-get -y -o Dpkg::Options::=--force-nosuch install busybox",
                100,
                "returned an error code (2)",
            ),
        ),
        REACHABLE,
    ),
    "a-package-can-order-the-build-without-its-script": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call("apt-get install -y busybox", 0, f"Generating {V8}"),
        ),
        REACHABLE | ALL_MODULES,
    ),
    "update-initramfs-u-of-a-package-waits-for-the-end": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call("apt-get install -y cryptsetup-initramfs", 0, "deferring update"),
            Call(f"lsinitramfs {V8}", 0, "usr/sbin/cryptsetup"),
            Call(f"lsinitramfs -l {V8}", 0, "cryptroot/crypttab"),
            Call(f"lsinitramfs -l {V8}", 0, " 1 root root "),
            Call(f"lsinitramfs {BCM2712}", 1, "No such file or directory"),
        ),
        REACHABLE | ALL_MODULES,
    ),
    "update-initramfs-u-skips-a-kernel-without-an-initramfs": Scenario(
        (
            Call("update-initramfs -u -k all", 0, f"Generating {V8}"),
            Call(f"lsinitramfs {BCM2712}", 1, "No such file or directory"),
            Call("update-initramfs -c -k all", 0, f"Generating {BCM2712}"),
            Call(f"lsinitramfs {BCM2712}", 0, "scripts"),
            Call(f"stat -c %a {BCM2712}", 0, "600"),
        ),
        ALL_MODULES,
    ),
    "update-initramfs-refuses-wrong-arguments": Scenario(
        (
            Call("update-initramfs", 2, "at least one of -c, -u, or -d"),
            Call("update-initramfs -c", 2, "Create mode requires a version argument"),
            Call("update-initramfs -u all", 2, ""),
        ),
        {},
    ),
    "update-initramfs-can-be-disabled": Scenario(
        (Call("update-initramfs -u", 0, "Not updating initramfs."),), DISABLED | ALL_MODULES
    ),
    "a-failing-hook-ends-the-build-and-keeps-the-old-file": Scenario(
        (
            Call("update-initramfs -u -k all", 1, f"failed for {BCM2712} with 1"),
            Call(f"stat -c %n {BCM2712}.new", 1, "No such file or directory"),
            Call(f"cat {BCM2712}", 0, "initramfs of the last build"),
        ),
        {**ALL_MODULES, BCM2712.lstrip("/"): "initramfs of the last build\n"},
    ),
    "a-hook-that-is-not-executable-is-skipped": Scenario(
        (Call("update-initramfs -c -k all", 0, f"Generating {BCM2712}"),), ALL_MODULES
    ),
    "lsinitramfs-needs-an-existing-file": Scenario(
        (
            Call("lsinitramfs", 2, "Usage: lsinitramfs"),
            Call("lsinitramfs /boot/none", 1, "/boot/none: No such file or directory"),
        ),
        {},
    ),
    "dropbearkey-never-overwrites-a-key": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call("apt-get install -y dropbear-bin", 0, ""),
            Call("dropbearkey -t ed25519 -f /tmp/key", 0, "ssh-ed25519 AAAA"),
            Call("dropbearkey -t ed25519 -f /tmp/key", 1, "File exists"),
            Call("rm /tmp/key", 0, ""),
            Call("dropbearkey -t ecdsa -f /tmp/key", 0, "failed: File exists"),
            Call("dropbearkey -y -f /tmp/key", 0, "ecdsa-sha2-nistp256 AAAA"),
            Call("dropbearkey -y -f /tmp/none", 255, "Failed reading '/tmp/none'"),
            Call("dropbearkey -t none -f /tmp/other", 1, "Unknown key type 'none'"),
        ),
        REACHABLE,
    ),
    "ssh-keygen-makes-only-the-missing-host-keys": Scenario(
        (
            Call("rm /etc/ssh/ssh_host_rsa_key", 0, ""),
            Call("ssh-keygen -A", 0, ""),
            Call("cat /etc/ssh/ssh_host_rsa_key.pub", 0, "ssh-rsa AAAA"),
            Call("cat /etc/ssh/ssh_host_ecdsa_key", 0, "stock host key"),
        ),
        {},
    ),
    "tor-checks-its-configuration": Scenario(
        (
            Call("apt-get update", 0, ""),
            Call("apt-get install -y tor", 0, ""),
            Call("rm /etc/hostname", 0, ""),
            Call(f"{ONION_ONLY} /tmp/onion", 1, "Unable to open configuration file"),
            Call("touch /etc/hostname", 0, ""),
            Call(f"{ONION_ONLY} /tmp/onion", 1, "with no ports configured"),
            Call("mkdir -m 755 /tmp/onion", 0, ""),
            Call(f"{ONION_ONLY} /tmp/onion --HiddenServicePort 22", 1, "are too permissive"),
            Call(f"{ONION_ONLY} /tmp/other --NoSuchOption", 1, "NoSuchOption"),
        ),
        REACHABLE,
    ),
    "the-account-programs-refuse-wrong-names": Scenario(
        (
            Call("usermod -l keeper ghost", 6, "user 'ghost' does not exist"),
            Call("usermod -l root pi", 9, "user 'root' already exists"),
            Call("groupmod -n keeper ghost", 6, "group 'ghost' does not exist"),
            Call("groupmod -n root pi", 9, "group 'root' already exists"),
            Call("useradd pi", 9, "user 'pi' already exists"),
            Call("useradd -m", 2, ""),
            Call("usermod -l", 2, ""),
            Call("userdel -r", 2, ""),
            Call("userdel --nosuch", 2, ""),
            Call("sh -c 'echo pi:secret | chpasswd --nosuch'", 2, ""),
            Call("getent passwd --nosuch", 64, ""),
            Call("userdel ghost", 6, "user 'ghost' does not exist"),
            Call("sh -c 'echo ghost:secret | chpasswd'", 1, ""),
            Call("sh -c 'echo pi: | chpasswd'", 1, ""),
            Call("getent group ghost", 2, ""),
            Call("getent group pi", 0, "pi:x:1000:"),
            Call("mkdir /home/keeper", 0, ""),
            Call("usermod -d /home/keeper -m pi", 12, "directory /home/keeper exists"),
        ),
        {},
    ),
    "systemctl-masks-a-unit-but-no-real-file": Scenario(
        (
            Call(MASK, 0, "/dev/null"),
            Call(MASK, 0, ""),
            Call(f"rm {UNIT_LINK}", 0, ""),
            Call(f"cp /etc/hostname {UNIT_LINK}", 0, ""),
            Call(MASK, 1, "already exists"),
            Call("systemctl mask --nosuch", 1, ""),
        ),
        {},
    ),
}
