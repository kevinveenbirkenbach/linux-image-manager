import os
import shutil
import subprocess
from pathlib import Path

import pytest

from lim import config, packages
from lim.core.errors import LimError

BUILDER = Path(__file__).parents[1] / "fixtures/update-initramfs.sh"


@pytest.fixture
def package_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PACKAGE_PATH", tmp_path)
    return tmp_path


def test_strips_comments_and_blank_lines(package_dir):
    (package_dir / "general.txt").write_text(
        "# header comment\nnano\ntree# inline comment\n\nhtop\n"
    )
    assert packages.get_packages("general") == ["nano", "tree", "htop"]


def test_multiple_collections_are_concatenated(package_dir):
    (package_dir / "a.txt").write_text("one\n")
    subdir = package_dir / "server"
    subdir.mkdir()
    (subdir / "luks.txt").write_text("two\nthree\n")
    assert packages.get_packages("a", "server/luks") == ["one", "two", "three"]


@pytest.mark.usefixtures("package_dir")
def test_missing_collection_raises():
    with pytest.raises(LimError):
        packages.get_packages("does-not-exist")


class TestAptLists:
    def test_are_refreshed_once_per_root(self, tmp_path, fake_runner):
        first, second = tmp_path / "first", tmp_path / "second"
        for root in (first, first, second):
            packages.install_packages("raspios", root, "tor")
        assert len(fake_runner.find(f"{first} ", "apt-get update")) == 1
        assert len(fake_runner.find(f"{second} ", "apt-get update")) == 1
        assert len(fake_runner.find("apt-get install", "tor")) == 3

    def test_a_failed_refresh_is_repeated_before_the_next_install(self, tmp_path, fake_runner):
        fake_runner.failures.add("apt-get update")
        with pytest.raises(LimError):
            packages.install_packages("raspios", tmp_path, "tor")
        assert fake_runner.find("apt-get install") == []
        fake_runner.failures.clear()
        packages.install_packages("raspios", tmp_path, "tor")
        assert len(fake_runner.find("apt-get update")) == 2


class TestDeferredInitramfsBuilds:
    @pytest.fixture
    def root(self, tmp_path):
        builder = tmp_path / "usr/sbin/update-initramfs"
        builder.parent.mkdir(parents=True)
        shutil.copy(BUILDER, builder)
        return tmp_path

    def _install(self, root, fake_runner):
        packages.install_packages("raspios", root, "cryptsetup-initramfs")
        command = fake_runner.find("apt-get install")[-1]
        given = [part for part in command if part.startswith("DPkg::Path=")]
        folders = given[0].removeprefix("DPkg::Path=") if given else "/usr/sbin"
        path = ":".join(f"{root}{folder}" for folder in folders.split(":"))
        env = {**os.environ, "PATH": path, "BUILDS": str(root / "builds")}
        subprocess.run(["update-initramfs", "-u"], env=env, check=True)

    def _builds(self, root):
        log = root / "builds"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def _leave_the_rest_of_a_killed_run(self, root):
        with packages.deferred_initramfs_builds(root):
            shutil.copytree(root / "run", root / "rest", symlinks=True)
        shutil.copytree(root / "rest", root / "run", symlinks=True, dirs_exist_ok=True)

    def test_maintainer_scripts_build_only_outside_of_it(self, root, fake_runner):
        with packages.deferred_initramfs_builds(root):
            self._install(root, fake_runner)
            assert self._builds(root) == 0
        self._install(root, fake_runner)
        assert self._builds(root) == 1

    def test_nothing_of_it_stays_in_the_image(self, root):
        before = sorted(root.rglob("*"))
        (root / "run").mkdir()
        with pytest.raises(LimError), packages.deferred_initramfs_builds(root):
            raise LimError("the install failed")
        assert sorted(path for path in root.rglob("*") if path != root / "run") == before

    def test_a_rest_of_a_killed_run_is_replaced(self, root, fake_runner):
        self._leave_the_rest_of_a_killed_run(root)
        with packages.deferred_initramfs_builds(root):
            self._install(root, fake_runner)
        assert self._builds(root) == 0
        assert list((root / "run").iterdir()) == []

    def test_a_folder_planted_in_the_image_defers_nothing(self, root, fake_runner):
        self._leave_the_rest_of_a_killed_run(root)
        self._install(root, fake_runner)
        assert self._builds(root) == 1

    def test_a_symlinked_run_folder_is_refused(self, root, tmp_path_factory):
        outside = tmp_path_factory.mktemp("outside")
        (root / "run").symlink_to(outside)
        with pytest.raises(LimError, match="symlink"), packages.deferred_initramfs_builds(root):
            pass
        assert list(outside.iterdir()) == []
