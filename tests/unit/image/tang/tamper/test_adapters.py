import io
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import apt, aptchain, command, pacman
from lim.image.security.tamper.records import Package
from tests.unit.image.tang.tamper.conftest import cached_package, sha

BOOT = Path("/boot/firmware")


def _tar(path, members):
    with tarfile.open(path, "w") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        directory = tarfile.TarInfo("./boot/firmware/overlays")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)
    return path


def test_boot_files_hashes_only_regular_files_under_the_boot_dir(tmp_path):
    archive = _tar(
        tmp_path / "a.tar",
        {"./boot/firmware/start4.elf": b"fw", "./usr/bin/vim": b"vim", ".PKGINFO": b"x"},
    )
    found = command.boot_files(["cat", str(archive)], BOOT)
    assert found == {("start4.elf", sha(b"fw"))}


def test_boot_files_fails_when_the_archive_tool_fails(tmp_path):
    with pytest.raises(LimError):
        command.boot_files(["cat", str(tmp_path / "missing.tar")], BOOT)


class TestApt:
    def test_targets_record_name_version_and_archive_sha256(self, tmp_path, commands):
        cached_package(tmp_path, "/var/cache/apt/archives/fw.deb", b"deb bytes")
        commands["dpkg-deb"] = b"raspi-firmware\t1:1.2024\n"
        found = apt.targets(tmp_path, ["/var/cache/apt/archives/fw.deb\n", "**REMOVE**"])
        assert found == (
            Package(
                "raspi-firmware", "1:1.2024", "/var/cache/apt/archives/fw.deb", sha(b"deb bytes")
            ),
        )

    def test_a_package_in_a_signed_index_passes(self, tmp_path, monkeypatch):
        package = cached_package(tmp_path, "/var/cache/apt/archives/fw.deb", b"deb bytes")
        signed = {(package.name, package.version, package.sha256)}
        monkeypatch.setattr(aptchain, "signed_packages", lambda _root: signed)
        assert apt.verifier(tmp_path)(package)

    @pytest.mark.parametrize("swap", ["archive", "index"])
    def test_a_changed_archive_or_an_unsigned_package_is_refused(self, tmp_path, monkeypatch, swap):
        package = cached_package(tmp_path, "/var/cache/apt/archives/fw.deb", b"deb bytes")
        signed = {(package.name, package.version, package.sha256)}
        if swap == "archive":
            (tmp_path / "var/cache/apt/archives/fw.deb").write_bytes(b"other bytes")
        else:
            signed = {(package.name, package.version, "b" * 64)}
        monkeypatch.setattr(aptchain, "signed_packages", lambda _root: signed)
        assert not apt.verifier(tmp_path)(package)

    def test_shipped_reads_the_data_tar_of_the_archive_inside_the_image(
        self, tmp_path, monkeypatch
    ):
        package = cached_package(tmp_path, "/var/cache/apt/archives/fw.deb", b"deb bytes")
        data = _tar(tmp_path / "data.tar", {"./boot/firmware/start4.elf": b"fw"})
        calls = []
        real_boot_files = command.boot_files

        def boot_files(argv, boot_dir):
            calls.append(argv)
            return real_boot_files(["cat", str(data)], boot_dir)

        monkeypatch.setattr(command, "boot_files", boot_files)
        assert apt.shipped(tmp_path, package, BOOT) == {("start4.elf", sha(b"fw"))}
        assert [argv[:3] for argv in calls] == [["chroot", str(tmp_path), "dpkg-deb"]]
        assert [argv[-1] for argv in calls] == [package.archive]

    @pytest.mark.parametrize(
        ("states", "interrupted"),
        [
            (b"ok\tinstalled\nok\tconfig-files\n", False),
            (b"ok\tinstalled\nok\thalf-configured\n", True),
            (b"ok\tinstalled\nok\tunpacked\n", True),
            (b"ok\tinstalled\nok\ttriggers-pending\n", True),
            (b"reinstreq\tinstalled\n", True),
        ],
    )
    def test_a_package_dpkg_left_unsettled_marks_the_run_interrupted(
        self, tmp_path, commands, states, interrupted
    ):
        commands["dpkg-query"] = states
        assert apt.interrupted(tmp_path) is interrupted

    def test_a_failing_dpkg_query_is_no_settled_run(self, tmp_path, commands):
        commands["dpkg-query"] = LimError("dpkg-query exited with 2")
        with pytest.raises(LimError):
            apt.interrupted(tmp_path)


class TestPacman:
    def test_targets_resolve_through_the_sync_db_and_skip_unknown_names(self, tmp_path, commands):
        cached = cached_package(
            tmp_path, "/var/cache/pacman/pkg/linux-6.6-1-aarch64.pkg.tar.zst", b"k"
        )
        commands["pacman-conf"] = b"/srv/missing/\n/var/cache/pacman/pkg/\n"

        def resolve(argv):
            if argv[-1] == "aur-thing":
                raise LimError("target not found")
            return f"{argv[-1]}\t6.6-1\t{argv[-1]}-6.6-1-aarch64.pkg.tar.zst\n".encode()

        commands["pacman"] = resolve
        found = pacman.targets(tmp_path, ["linux", "aur-thing", "uncached"])
        assert found == (Package("linux", "6.6-1", cached.archive, cached.sha256),)

    def test_a_target_resolves_to_its_own_line_among_dependencies(self, tmp_path, commands):
        cached = cached_package(
            tmp_path, "/var/cache/pacman/pkg/linux-6.6-1-aarch64.pkg.tar.zst", b"k"
        )
        commands["pacman-conf"] = b"/var/cache/pacman/pkg/\n"
        commands["pacman"] = (
            b"kmod\t33-1\tkmod-33-1-aarch64.pkg.tar.zst\n"
            b"linux\t6.6-1\tlinux-6.6-1-aarch64.pkg.tar.zst\n"
        )
        found = pacman.targets(tmp_path, ["linux"])
        assert found == (Package("linux", "6.6-1", cached.archive, cached.sha256),)

    def test_a_replaced_name_resolving_to_its_successor_is_skipped(self, tmp_path, commands):
        commands["pacman-conf"] = b"/var/cache/pacman/pkg/\n"
        commands["pacman"] = b"linux-rpi\t6.6-1\tlinux-rpi-6.6-1-aarch64.pkg.tar.zst\n"
        assert pacman.targets(tmp_path, ["linux-raspberrypi4"]) == ()

    @pytest.mark.parametrize(("signature", "good"), [(True, True), (True, False), (False, True)])
    def test_the_detached_signature_must_verify(self, tmp_path, monkeypatch, signature, good):
        package = cached_package(tmp_path, "/var/cache/pacman/pkg/linux.pkg.tar.zst", b"k")
        if signature:
            cached_package(tmp_path, "/var/cache/pacman/pkg/linux.pkg.tar.zst.sig", b"sig")
        checked = []

        def succeeds(argv):
            checked.append(argv)
            return good

        monkeypatch.setattr(command, "succeeds", succeeds)
        assert pacman.verifier(tmp_path)(package) is (signature and good)
        expected = [["chroot", str(tmp_path), "pacman-key", "--verify", f"{package.archive}.sig"]]
        assert checked == (expected if signature else [])

    def test_a_changed_archive_is_refused_before_the_signature_check(self, tmp_path, monkeypatch):
        package = cached_package(tmp_path, "/var/cache/pacman/pkg/linux.pkg.tar.zst", b"k")
        cached_package(tmp_path, "/var/cache/pacman/pkg/linux.pkg.tar.zst.sig", b"sig")
        (tmp_path / "var/cache/pacman/pkg/linux.pkg.tar.zst").write_bytes(b"evil")
        monkeypatch.setattr(command, "succeeds", lambda _argv: True)
        assert not pacman.verifier(tmp_path)(package)


HOLD_LOCK = (
    "import fcntl, sys\n"
    "with open(sys.argv[1], 'r+b') as lock:\n"
    "    fcntl.lockf(lock, fcntl.LOCK_EX)\n"
    "    print('held', flush=True)\n"
    "    sys.stdin.read()\n"
)


def test_apt_is_busy_only_while_another_process_holds_the_frontend_lock(tmp_path):
    lock = tmp_path / "var/lib/dpkg/lock-frontend"
    assert apt.busy(tmp_path) is False
    lock.parent.mkdir(parents=True)
    lock.touch()
    assert apt.busy(tmp_path) is False
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_LOCK, str(lock)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    try:
        assert holder.stdout.readline() == b"held\n"
        assert apt.busy(tmp_path) is True
    finally:
        holder.communicate(b"")
    assert apt.busy(tmp_path) is False


def test_pacman_is_busy_while_its_database_lock_exists(tmp_path):
    lock = tmp_path / "var/lib/pacman/db.lck"
    assert pacman.busy(tmp_path) is False
    lock.parent.mkdir(parents=True)
    lock.touch()
    assert pacman.busy(tmp_path) is True
