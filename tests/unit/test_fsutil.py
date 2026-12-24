import errno
import os
from pathlib import Path

import pytest

from lim.core import fsutil
from lim.core.errors import LimError


def test_refuse_symlinks_passes_plain_and_missing_components(tmp_path):
    (tmp_path / "etc").mkdir()
    fsutil.refuse_symlinks(tmp_path, tmp_path / "etc/fstab")


@pytest.mark.parametrize("linked", ["etc", "etc/fstab"])
def test_refuse_symlinks_rejects_any_linked_component(tmp_path, linked):
    root = tmp_path / "root"
    (root / linked).parent.mkdir(parents=True, exist_ok=True)
    (root / linked).symlink_to(tmp_path)
    with pytest.raises(LimError, match="Refusing to follow the symlink"):
        fsutil.refuse_symlinks(root, root / "etc/fstab")


def test_refuse_symlinks_rejects_a_special_file_the_write_would_go_through(tmp_path):
    (tmp_path / "etc").mkdir()
    os.mkfifo(tmp_path / "etc/hostname")
    with pytest.raises(LimError, match="special file"):
        fsutil.refuse_symlinks(tmp_path, tmp_path / "etc/hostname")


def test_replace_in_file_replaces_all_occurrences(tmp_path):
    target = tmp_path / "conf"
    target.write_text("MODULES=()\nHOOKS=(base)\nMODULES=()\n")
    fsutil.replace_in_file("MODULES=()", "MODULES=(x)", target)
    assert target.read_text() == "MODULES=(x)\nHOOKS=(base)\nMODULES=(x)\n"


def test_replace_in_file_fails_when_search_missing(tmp_path):
    target = tmp_path / "conf"
    target.write_text("nothing here\n")
    with pytest.raises(LimError):
        fsutil.replace_in_file("MODULES=()", "MODULES=(x)", target)
    assert target.read_text() == "nothing here\n"


def test_ensure_line_appends_once(tmp_path):
    target = tmp_path / "fstab"
    target.write_text("existing entry\n")
    assert fsutil.ensure_line_in_file("new entry", target) is True
    assert fsutil.ensure_line_in_file("new entry", target) is False
    assert target.read_text() == "existing entry\nnew entry\n"


def test_ensure_line_creates_file_and_handles_missing_newline(tmp_path):
    target = tmp_path / "crypttab"
    assert fsutil.ensure_line_in_file("first", target) is True
    target.write_text("no newline at end")
    assert fsutil.ensure_line_in_file("second", target) is True
    assert target.read_text() == "no newline at end\nsecond\n"


def test_drop_fstab_mount_removes_matching_mount_only(tmp_path):
    target = tmp_path / "fstab"
    target.write_text(
        "# comment / stays\n"
        "PARTUUID=aa-02  /  ext4  defaults  0  1\n"
        "PARTUUID=aa-01  /boot/firmware  vfat  defaults  0  2\n"
    )
    fsutil.drop_fstab_mount("/", target)
    remaining = target.read_text()
    assert "PARTUUID=aa-02" not in remaining
    assert "# comment / stays" in remaining
    assert "/boot/firmware" in remaining


def test_drop_fstab_mount_is_noop_when_absent(tmp_path):
    target = tmp_path / "fstab"
    target.write_text("PARTUUID=aa-01  /boot  vfat  defaults  0  2\n")
    fsutil.drop_fstab_mount("/", target)
    assert target.read_text() == "PARTUUID=aa-01  /boot  vfat  defaults  0  2\n"
    fsutil.drop_fstab_mount("/", tmp_path / "missing")


def test_only_a_folder_that_answers_counts_as_not_mounted(tmp_path, monkeypatch):
    assert not fsutil.may_be_mounted(tmp_path)
    assert not fsutil.may_be_mounted(tmp_path / "missing")
    assert fsutil.may_be_mounted(Path("/proc"))

    def broken(_path):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(Path, "lstat", broken)
    assert fsutil.may_be_mounted(tmp_path)
