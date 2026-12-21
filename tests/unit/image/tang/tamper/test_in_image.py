from pathlib import Path

import pytest

from lim.image.security.tamper import apt, command, pacman
from lim.image.security.tamper.records import Package
from tests.unit.image.tang.tamper.conftest import cached_package, sha

BOOT = Path("/boot/firmware")
DEB = "/var/cache/apt/archives/fw.deb"
PKG = "/var/cache/pacman/pkg/linux.pkg.tar.zst"


@pytest.fixture
def tar_reads(monkeypatch):
    seen = []

    def boot_files(argv, _boot_dir):
        seen.append(argv)
        return set()

    monkeypatch.setattr(command, "boot_files", boot_files)
    return seen


@pytest.fixture
def verifications(monkeypatch):
    seen = []

    def succeeds(argv):
        seen.append(argv)
        return True

    monkeypatch.setattr(command, "succeeds", succeeds)
    return seen


def _inside(argv, root):
    assert argv[:2] == ["chroot", str(root)]
    assert not any(str(root) in part for part in argv[2:])
    return argv[2:]


def test_dpkg_deb_reads_the_archive_inside_the_image(tmp_path, commands):
    cached_package(tmp_path, DEB, b"deb")
    commands["dpkg-deb"] = b"fw\t1.0\n"
    apt.targets(tmp_path, [DEB])
    tool = _inside(commands.seen[0], tmp_path)
    assert (tool[0], tool[-1]) == ("dpkg-deb", DEB)


def test_dpkg_query_reads_the_package_database_of_the_image(tmp_path, commands):
    commands["dpkg-query"] = b"ok\tinstalled\n"
    assert not apt.interrupted(tmp_path)
    assert _inside(commands.seen[0], tmp_path)[0] == "dpkg-query"


@pytest.mark.parametrize(
    ("adapter", "tool", "argument"), [(apt, "dpkg-deb", DEB), (pacman, "bsdtar", f"@{PKG}")]
)
def test_shipped_files_are_listed_inside_the_image(tmp_path, tar_reads, adapter, tool, argument):
    archive = argument.removeprefix("@")
    adapter.shipped(tmp_path, Package("pkg", "1.0", archive, sha(b"k")), BOOT)
    listed = _inside(tar_reads[0], tmp_path)
    assert (listed[0], listed[-1]) == (tool, argument)


def test_pacman_key_checks_the_signature_with_the_keyring_of_the_image(tmp_path, verifications):
    package = cached_package(tmp_path, PKG, b"k")
    cached_package(tmp_path, f"{PKG}.sig", b"sig")
    assert pacman.verifier(tmp_path)(package)
    checked = _inside(verifications[0], tmp_path)
    assert (checked[0], checked[-1]) == ("pacman-key", f"{PKG}.sig")


def test_pacman_resolves_targets_inside_the_image(tmp_path, commands):
    commands["pacman-conf"] = b"/var/cache/pacman/pkg/\n"
    commands["pacman"] = b""
    assert pacman.targets(tmp_path, ["linux"]) == ()
    assert [_inside(argv, tmp_path)[0] for argv in commands.seen] == ["pacman-conf", "pacman"]


def test_on_the_image_itself_the_tools_run_without_chroot(commands, tar_reads):
    commands["dpkg-query"] = b"ok\tinstalled\n"
    apt.interrupted(command.IMAGE_ROOT)
    apt.shipped(command.IMAGE_ROOT, Package("fw", "1.0", DEB, sha(b"d")), BOOT)
    pacman.shipped(command.IMAGE_ROOT, Package("linux", "1.0", PKG, sha(b"k")), BOOT)
    ran = [*commands.seen, *tar_reads]
    assert [argv[0] for argv in ran] == ["dpkg-query", "dpkg-deb", "bsdtar"]
    assert [argv[-1] for argv in tar_reads] == [DEB, f"@{PKG}"]
