import re
from pathlib import Path

from tests.e2e.image.guided._opened_disk import Disk

READ_BY_A_PI_4 = ("[all]", "[pi4]")
U_BOOT_LOAD = re.compile(r"\bload \S+ \S+ \$\{ramdisk_addr_r\} /?([^\s;]+)")


def _lines_for_a_pi_4(config: Path) -> list[str]:
    applies, lines = True, []
    for line in map(str.strip, config.read_text().splitlines()):
        if line.startswith("["):
            applies = line in READ_BY_A_PI_4
        elif applies and line.startswith("include "):
            lines += _lines_for_a_pi_4(config.parent / line.split()[1])
        elif applies:
            lines.append(line)
    return lines


def _matching_the_kernel(settings: dict[str, str]) -> str:
    if "kernel" in settings:
        kernel = settings["kernel"]
    else:
        kernel = "kernel7l.img" if settings.get("arm_64bit") == "0" else "kernel8.img"
    return "initramfs" + kernel.removeprefix("kernel").removesuffix(".img")


def _settings_for_a_pi_4(config: Path) -> dict[str, str]:
    if not config.is_file():
        return {}
    settings = {}
    for line in _lines_for_a_pi_4(config):
        words = line.replace("=", " ", 1).split()
        if len(words) > 1:
            settings["initramfs" if words[0] == "ramfsfile" else words[0]] = words[1]
    return settings


def _by_the_firmware(settings: dict[str, str]) -> list[str]:
    if "initramfs" in settings:
        return [settings["initramfs"]]
    if settings.get("auto_initramfs") == "1":
        return [_matching_the_kernel(settings)]
    return []


def _by_u_boot(script: Path) -> list[str]:
    lines = map(str.strip, script.read_bytes().decode(errors="replace").splitlines())
    return [name for line in lines if line[:1] != "#" for name in U_BOOT_LOAD.findall(line)]


def _starts_u_boot(settings: dict[str, str]) -> bool:
    return "kernel" not in settings or settings["kernel"] == "kernel8.img"


def assert_loaded_by_a_pi_4(disk: Disk, expected: str) -> None:
    script, config = disk.boot / "boot.scr", disk.boot / "config.txt"
    settings = _settings_for_a_pi_4(config)
    if script.is_file() and _starts_u_boot(settings):
        chooser, loaded = script.name, _by_u_boot(script)
    else:
        chooser, loaded = config.name, _by_the_firmware(settings)
    named = ", ".join(loaded) if loaded else "no initramfs"
    assert set(loaded) == {expected}, f"a Pi 4 would not load {expected}: {chooser} loads {named}"
