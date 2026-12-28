from pathlib import Path

from tests.e2e.qemu import _config

ARCH_CONTAINER_IMAGE = "archlinux:latest"
CONTAINER_ENTRY = "scripts/arch-container.sh"

_HOST_TOOLS = {
    "arch": ["pacstrap", "arch-chroot", "cryptsetup", "tor"],
    "debian": ["debootstrap", "cryptsetup", "tor"],
}


def choose_builder(os_family: str, *, has_pacstrap: bool) -> str:
    if os_family == "arch" and not has_pacstrap:
        return "container"
    return "host"


def required_build_tools(os_family: str, arch: str, kind: str, host_machine: str) -> list[str]:
    if kind == "container":
        if arch != "x86_64":
            raise ValueError("The Arch container build only produces x86_64 images.")
        return ["docker"]
    tools = list(_HOST_TOOLS[os_family])
    if os_family == "debian" and _config.is_foreign(arch, host_machine):
        tools.append(f"qemu-{arch}-static")
    return tools


def host_build_argv(script: Path, env_names: list[str], *, as_root: bool) -> list[str]:
    prefix = [] if as_root else ["sudo", "-n", f"--preserve-env={','.join(env_names)}"]
    return [*prefix, "bash", str(script)]


def container_build_argv(
    entry: Path,
    env_names: list[str],
    work_dir: Path,
    repo_root: Path,
    image: str,
) -> list[str]:
    argv = [
        "docker",
        "run",
        "--rm",
        "--privileged",
        "--volume",
        "/dev:/dev",
        "--volume",
        f"{work_dir}:{work_dir}",
        "--volume",
        f"{repo_root}:{repo_root}:ro",
    ]
    for name in env_names:
        argv += ["--env", name]
    return [*argv, image, "bash", str(entry)]
