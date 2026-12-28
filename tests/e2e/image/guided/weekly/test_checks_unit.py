import io
import json
import tarfile

import pytest

from lim.image.security import unlock
from tests.e2e.fixtures import account
from tests.e2e.image import _answers
from tests.e2e.image.guided._opened_disk import Disk
from tests.e2e.image.guided.weekly.checks import _disk as checks_of_the_disk
from tests.e2e.image.guided.weekly.checks import _start_files, _systems
from tests.e2e.image.source import _raspios

RASPIOS_CONFIG = (_raspios.RASPIOS / "boot/config.txt").read_text()
AUTOMATIC = "auto_initramfs=1\n"
NAMED = "initramfs initramfs8 followkernel\n"
LOAD = "load ${devtype} ${devnum}:${bootpart} ${ramdisk_addr_r} /"


def _disk(folder, files: dict[str, str]) -> Disk:
    for name, text in files.items():
        (folder / name).write_text(text)
    return Disk("boot-uuid", "luks-uuid", folder, folder)


@pytest.mark.parametrize(
    "files",
    [
        {"config.txt": RASPIOS_CONFIG},
        {"config.txt": NAMED},
        {"config.txt": f"[pi5]\nauto_initramfs=0\n[pi4]\n{AUTOMATIC}"},
        {"config.txt": "include extra.txt\n", "extra.txt": AUTOMATIC},
        {"config.txt": "", "boot.scr": f"if {LOAD}initramfs8; then\n"},
    ],
    ids=["raspios", "named", "for this model", "included", "u-boot"],
)
def test_the_checked_start_file_that_a_pi_4_loads_passes(tmp_path, files):
    _start_files.assert_loaded_by_a_pi_4(_disk(tmp_path, files), "initramfs8")


@pytest.mark.parametrize(
    ("files", "loads"),
    [
        ({"config.txt": RASPIOS_CONFIG.replace("auto_initramfs=1", "auto_initramfs=0")}, "no "),
        ({"config.txt": "#auto_initramfs=1\n"}, "no "),
        ({"config.txt": f"[pi5]\n{AUTOMATIC}[all]\n"}, "no "),
        ({"config.txt": f"{AUTOMATIC}initramfs other.img followkernel\n"}, "other.img"),
        ({"config.txt": f"{NAMED}[pi4]\nramfsfile=other.img\n"}, "other.img"),
        ({"config.txt": f"{AUTOMATIC}kernel=kernel_2712.img\n"}, "initramfs_2712"),
        ({"config.txt": f"{AUTOMATIC}arm_64bit=0\n"}, "initramfs7l"),
        ({"config.txt": "include extra.txt\n", "extra.txt": "initramfs other.img\n"}, "other.img"),
        ({"config.txt": "kernel=Image\n", "boot.scr": f"{LOAD}initramfs8\n"}, "no "),
        ({"config.txt": NAMED, "boot.scr": f"{LOAD}other.img\n"}, "other.img"),
        ({"config.txt": NAMED, "boot.scr": f"# {LOAD}initramfs8\n"}, "no "),
    ],
)
def test_another_start_file_or_none_is_refused(tmp_path, files, loads):
    with pytest.raises(AssertionError, match=rf"would not load initramfs8: \S+ loads {loads}"):
        _start_files.assert_loaded_by_a_pi_4(_disk(tmp_path, files), "initramfs8")


def _downloaded_tarball(path, names: list[str]) -> None:
    with tarfile.open(path, "w:gz") as archive:
        for name in names:
            member = tarfile.TarInfo(name)
            member.size = len(name)
            archive.addfile(member, io.BytesIO(name.encode()))


@pytest.mark.parametrize(
    ("names", "keys"),
    [
        (["./etc/hostname"], 0),
        (
            [
                f"./etc/ssh/ssh_host_{kind}_key{end}"
                for kind in ("rsa", "ed25519")
                for end in ("", ".pub")
            ],
            2,
        ),
    ],
    ids=["none", "two pairs"],
)
def test_the_log_says_how_many_host_keys_the_image_brought(
    monkeypatch, tmp_path, capsys, names, keys
):
    monkeypatch.setattr(account, "HOME_BASE", tmp_path)
    home = tmp_path / "operator"
    images = home / "Software/Images"
    images.mkdir(parents=True)
    _downloaded_tarball(images / "image.tar.gz", names)
    records = unlock.records_dir(home)
    records.mkdir(parents=True)
    (records / f"{_answers.HOSTNAME}.json").write_text(json.dumps({"target": "a.onion"}))
    finished = Disk("boot-uuid", "luks-uuid", tmp_path, tmp_path)
    checks_of_the_disk.read(_systems.ARCH, "operator", finished, tmp_path)
    assert capsys.readouterr().out == f"the downloaded image brought {keys} host keys\n"
