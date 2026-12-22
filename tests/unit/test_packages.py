import pytest

from lim import config, packages
from lim.core.errors import LimError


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


def test_missing_collection_raises(package_dir):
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
