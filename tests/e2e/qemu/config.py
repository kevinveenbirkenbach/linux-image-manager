from dataclasses import dataclass
from pathlib import Path

BOOT_OK_MARKER = "LIM_UNLOCK_BOOT_OK"

HOST_KEY_ALIAS = "boot.lim-e2e"

_SERIAL_CONSOLE = {"x86_64": "ttyS0", "aarch64": "ttyAMA0"}
_QEMU_BINARY = {"x86_64": "qemu-system-x86_64", "aarch64": "qemu-system-aarch64"}


@dataclass
class QemuSpec:
    arch: str
    work_dir: Path
    image_path: Path
    kernel_path: Path
    initramfs_path: Path
    luks_uuid: str
    mapper_name: str
    passphrase: str
    ssh_key_path: Path
    onion_address: str = ""
    socks_port: int = 9050
    memory_mb: int = 2048
    accel: str = "tcg"
    os_family: str = "arch"
    unlock_command: str = ""
    direct_ssh_port: int = 0

    @property
    def serial_log(self) -> Path:
        return self.work_dir / "serial.log"

    @property
    def known_hosts_path(self) -> Path:
        return self.work_dir / "known_hosts"


def qemu_binary(arch: str) -> str:
    if arch not in _QEMU_BINARY:
        raise ValueError(f"Unsupported arch: {arch}")
    return _QEMU_BINARY[arch]


def kernel_cmdline(spec: QemuSpec) -> str:
    console = _SERIAL_CONSOLE[spec.arch]
    if spec.os_family == "debian":
        crypt = f"root=/dev/mapper/{spec.mapper_name} rw"
    else:
        crypt = (
            f"cryptdevice=UUID={spec.luks_uuid}:{spec.mapper_name} "
            f"root=/dev/mapper/{spec.mapper_name} rw"
        )
    return f"{crypt} ip=::::lim-e2e:eth0:dhcp net.ifnames=0 console=tty0 console={console}"


def qemu_argv(spec: QemuSpec) -> list[str]:
    argv = [qemu_binary(spec.arch)]
    net_device = "virtio-net-pci" if spec.arch == "x86_64" else "virtio-net-device"
    if spec.arch == "x86_64":
        argv += ["-machine", "q35"]
    else:
        argv += ["-machine", "virt", "-cpu", "cortex-a72"]
    if spec.accel == "kvm":
        argv += ["-cpu", "host", "-accel", "kvm"]
    elif spec.arch == "x86_64":
        argv += ["-cpu", "max", "-accel", "tcg"]
    netdev = "user,id=net0"
    if spec.direct_ssh_port:
        netdev += f",hostfwd=tcp:127.0.0.1:{spec.direct_ssh_port}-:22"
    argv += [
        "-m",
        str(spec.memory_mb),
        "-kernel",
        str(spec.kernel_path),
        "-initrd",
        str(spec.initramfs_path),
        "-append",
        kernel_cmdline(spec),
        "-drive",
        f"file={spec.image_path},if=virtio,format=raw",
        "-netdev",
        netdev,
        "-device",
        f"{net_device},netdev=net0",
        "-nographic",
        "-serial",
        f"file:{spec.serial_log}",
        "-no-reboot",
    ]
    return argv


def ssh_proxy_command(socks_port: int) -> str:
    return f"ncat --proxy 127.0.0.1:{socks_port} --proxy-type socks5 %h %p"


def ssh_argv(spec: QemuSpec) -> list[str]:
    argv = [
        "ssh",
        "-tt",
        "-o",
        f"HostKeyAlias={HOST_KEY_ALIAS}",
        "-o",
        f"UserKnownHostsFile={spec.known_hosts_path}",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "BatchMode=yes",
        "-i",
        str(spec.ssh_key_path),
    ]
    if spec.direct_ssh_port:
        argv += ["-p", str(spec.direct_ssh_port), "root@127.0.0.1"]
    else:
        argv += [
            "-o",
            f"ProxyCommand={ssh_proxy_command(spec.socks_port)}",
            f"root@{spec.onion_address}",
        ]
    if spec.unlock_command:
        argv.append(spec.unlock_command)
    return argv
