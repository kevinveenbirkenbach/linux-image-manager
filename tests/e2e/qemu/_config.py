from dataclasses import dataclass
from pathlib import Path

BOOT_OK_MARKER = "LIM_UNLOCK_BOOT_OK"

HOST_KEY_ALIAS = "boot.lim-e2e"

_SERIAL_CONSOLE = {"x86_64": "ttyS0", "aarch64": "ttyAMA0"}
_QEMU_BINARY = {"x86_64": "qemu-system-x86_64", "aarch64": "qemu-system-aarch64"}
_MACHINE = {"x86_64": "q35", "aarch64": "virt"}
_TCG_CPU = {"x86_64": "max", "aarch64": "cortex-a72"}
_NET_DEVICE = {"x86_64": "virtio-net-pci", "aarch64": "virtio-net-device"}
_HOST_ARCH_ALIASES = {"AMD64": "x86_64", "amd64": "x86_64", "arm64": "aarch64"}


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
    cpus: int
    tor_control: Path | None
    data_disks: tuple[Path, ...]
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
        root = f"root=/dev/mapper/{spec.mapper_name} rw"
    elif spec.os_family == "plain":
        root = "root=/dev/vda rw"
    else:
        root = (
            f"cryptdevice=UUID={spec.luks_uuid}:{spec.mapper_name} "
            f"root=/dev/mapper/{spec.mapper_name} rw"
        )
    return f"{root} ip=::::lim-e2e:eth0:dhcp net.ifnames=0 console=tty0 console={console}"


def is_foreign(arch: str, host_machine: str) -> bool:
    if host_machine in _HOST_ARCH_ALIASES:
        return arch != _HOST_ARCH_ALIASES[host_machine]
    return arch != host_machine


def _cpu_args(spec: QemuSpec) -> list[str]:
    if spec.accel == "kvm":
        return ["-cpu", "host", "-accel", "kvm"]
    return ["-cpu", _TCG_CPU[spec.arch], "-accel", "tcg"]


def _data_disk_args(spec: QemuSpec) -> list[str]:
    drives = [f"file={disk},if=virtio,format=raw" for disk in spec.data_disks]
    return [part for drive in drives for part in ("-drive", drive)]


def qemu_argv(spec: QemuSpec) -> list[str]:
    binary = qemu_binary(spec.arch)
    netdev = "user,id=net0"
    if spec.direct_ssh_port:
        netdev += f",hostfwd=tcp:127.0.0.1:{spec.direct_ssh_port}-:22"
    return [
        binary,
        "-machine",
        _MACHINE[spec.arch],
        *_cpu_args(spec),
        "-smp",
        str(spec.cpus),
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
        *_data_disk_args(spec),
        "-netdev",
        netdev,
        "-device",
        f"{_NET_DEVICE[spec.arch]},netdev=net0",
        "-nographic",
        "-serial",
        f"file:{spec.serial_log}",
        "-no-reboot",
    ]


def ssh_proxy_command(socks_port: int) -> str:
    return f"ncat --proxy 127.0.0.1:{socks_port} --proxy-type socks5 %h %p"


def _login_options(spec: QemuSpec) -> list[str]:
    return [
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


def system_ssh_argv(spec: QemuSpec, command: str) -> list[str]:
    port = str(spec.direct_ssh_port)
    return ["ssh", *_login_options(spec), "-p", port, "root@127.0.0.1", command]


def ssh_argv(spec: QemuSpec) -> list[str]:
    argv = ["ssh", "-tt", *_login_options(spec)]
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
