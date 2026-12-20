import hashlib

import pytest

from lim.core.errors import LimError
from lim.image.security.tang import hashes


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def boot(tmp_path):
    root = tmp_path / "boot"
    (root / "loader").mkdir(parents=True)
    (root / "grub").mkdir()
    (root / "kernel8.img").write_bytes(b"kernel")
    (root / "config.txt").write_bytes(b"arm_64bit=1\n")
    (root / "cmdline.txt").write_bytes(b"root=/dev/mapper/root\n")
    (root / "grub" / "grubenv").write_bytes(b"saved_entry=1")
    (root / "grubenv").write_bytes(b"saved_entry=2")
    (root / "loader" / "random-seed").write_bytes(b"seed")
    (root / "loader" / "loader.conf").write_bytes(b"timeout 3\n")
    return root


def test_every_file_is_hashed_with_sorted_relative_paths(boot):
    result = hashes.hash_boot_dir(boot)
    assert list(result) == sorted(result)
    assert result == {
        "cmdline.txt": sha(b"root=/dev/mapper/root\n"),
        "config.txt": sha(b"arm_64bit=1\n"),
        "kernel8.img": sha(b"kernel"),
        "loader/loader.conf": sha(b"timeout 3\n"),
    }


def test_every_exclusion_names_its_reason():
    assert all(reason.strip() for reason in hashes.EXCLUDED.values())


def test_config_and_cmdline_stay_checked(boot):
    result = hashes.hash_boot_dir(boot)
    assert "config.txt" in result
    assert "cmdline.txt" in result


def test_firstboot_removing_its_init_token_leaves_cmdline_equal(boot):
    firstboot = b"root=/dev/mapper/root init=/usr/lib/raspberrypi-sys-mods/firstboot\n"
    (boot / "cmdline.txt").write_bytes(firstboot)
    before = hashes.hash_boot_dir(boot)
    (boot / "cmdline.txt").write_bytes(b"root=/dev/mapper/root\n")
    assert hashes.compare(before, hashes.hash_boot_dir(boot)).empty()
    (boot / "cmdline.txt").write_bytes(b"root=/dev/mapper/root init=/bin/sh\n")
    assert hashes.compare(before, hashes.hash_boot_dir(boot)).changed == ("cmdline.txt",)


def test_the_firstboot_token_splitting_an_argument_changes_cmdline(boot):
    before = hashes.hash_boot_dir(boot)
    split = b"root=/dev/mapper/ro init=/usr/lib/raspberrypi-sys-mods/firstbootot\n"
    (boot / "cmdline.txt").write_bytes(split)
    assert hashes.compare(before, hashes.hash_boot_dir(boot)).changed == ("cmdline.txt",)


def test_grubenv_and_random_seed_changes_leave_the_map_equal(boot):
    before = hashes.hash_boot_dir(boot)
    (boot / "grub" / "grubenv").write_bytes(b"saved_entry=9")
    (boot / "grubenv").write_bytes(b"changed")
    (boot / "loader" / "random-seed").write_bytes(b"other seed")
    assert hashes.compare(before, hashes.hash_boot_dir(boot)).empty()


def test_exclusion_matches_whole_path_components_only():
    assert hashes.is_excluded("grub/grubenv")
    assert hashes.is_excluded("EFI/loader/random-seed")
    assert not hashes.is_excluded("notgrubenv")
    assert not hashes.is_excluded("random-seed")
    assert not hashes.is_excluded("loader/random-seed.bak")


def test_symlink_in_the_boot_dir_is_refused(boot):
    (boot / "link").symlink_to(boot / "kernel8.img")
    with pytest.raises(LimError, match="symbolic link"):
        hashes.hash_boot_dir(boot)


def test_symlinked_directory_in_the_boot_dir_is_refused(boot, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "stage2.bin").write_bytes(b"x")
    (boot / "linked").symlink_to(outside, target_is_directory=True)
    with pytest.raises(LimError, match="symbolic link"):
        hashes.hash_boot_dir(boot)


def test_file_name_with_a_newline_is_refused(boot):
    (boot / "bad\nname").write_bytes(b"x")
    with pytest.raises(LimError, match="newline"):
        hashes.hash_boot_dir(boot)


def test_written_file_is_sha256sum_compatible(boot, tmp_path):
    target = tmp_path / "etc" / "lim" / "boot-files.sha256"
    result = hashes.hash_boot_dir(boot)
    hashes.write(target, result)
    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines == [f"{result[path]}  {path}" for path in sorted(result)]
    assert target.stat().st_mode & 0o777 == 0o644


def test_write_leaves_no_temporary_file_and_replaces_the_old_one(boot, tmp_path):
    target = tmp_path / "boot-files.sha256"
    hashes.write(target, {"a": sha(b"1")})
    hashes.write(target, {"b": sha(b"2")})
    assert hashes.read(target) == {"b": sha(b"2")}
    assert [path.name for path in tmp_path.iterdir() if path.name.startswith("boot-files")] == [
        "boot-files.sha256"
    ]


def test_read_returns_what_write_stored(boot, tmp_path):
    target = tmp_path / "boot-files.sha256"
    result = hashes.hash_boot_dir(boot)
    hashes.write(target, result)
    assert hashes.read(target) == result


@pytest.mark.parametrize(
    "text",
    [
        "not a hash line\n",
        f"{'A' * 64}  upper\n",
        f"{'a' * 64} single-space\n",
        f"{'a' * 63}  short\n",
    ],
)
def test_malformed_lines_are_refused_naming_the_line(tmp_path, text):
    source = tmp_path / "boot-files.sha256"
    source.write_text(text, encoding="utf-8")
    with pytest.raises(LimError, match="line 1"):
        hashes.read(source)


def test_duplicate_path_is_refused(tmp_path):
    source = tmp_path / "boot-files.sha256"
    source.write_text(f"{'a' * 64}  x\n{'b' * 64}  x\n", encoding="utf-8")
    with pytest.raises(LimError, match="repeats"):
        hashes.read(source)


def test_unreadable_hash_file_is_refused(tmp_path):
    with pytest.raises(LimError, match="not readable"):
        hashes.read(tmp_path / "missing")


def test_compare_reports_changed_added_removed_sorted(boot):
    stored = hashes.hash_boot_dir(boot)
    (boot / "kernel8.img").write_bytes(b"evil kernel")
    (boot / "config.txt").write_bytes(b"changed")
    (boot / "new.bin").write_bytes(b"new")
    (boot / "a.bin").write_bytes(b"new")
    (boot / "cmdline.txt").unlink()
    difference = hashes.compare(stored, hashes.hash_boot_dir(boot))
    assert difference.changed == ("config.txt", "kernel8.img")
    assert difference.added == ("a.bin", "new.bin")
    assert difference.removed == ("cmdline.txt",)
    assert not difference.empty()


def test_compare_of_equal_maps_is_empty():
    same = {"a": sha(b"1")}
    assert hashes.compare(same, dict(same)).empty()
