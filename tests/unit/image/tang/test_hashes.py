import os
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.security.tang import boot_files, hashes
from tests.unit.image.tang.tamper.conftest import break_reading, sha, watch_image

EXPECTED = {
    "cmdline.txt": sha(b"root=/dev/mapper/root\n"),
    "config.txt": sha(b"arm_64bit=1\n"),
    "kernel8.img": sha(b"kernel"),
    "loader/loader.conf": sha(b"timeout 3\n"),
}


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
    assert result == EXPECTED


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


def test_the_ssh_marker_may_vanish_but_not_appear_or_change(boot):
    without = hashes.hash_boot_dir(boot)
    (boot / "ssh").write_bytes(b"")
    marked = hashes.hash_boot_dir(boot)
    assert hashes.compare(marked, without).empty()
    assert hashes.compare(without, marked).added == ("ssh",)
    (boot / "ssh").write_bytes(b"other")
    assert hashes.compare(marked, hashes.hash_boot_dir(boot)).changed == ("ssh",)
    (boot / "ssh").write_bytes(b"")
    assert hashes.compare(marked, hashes.hash_boot_dir(boot)).empty()


def test_exclusion_matches_whole_path_components_only():
    assert hashes.is_excluded("grub/grubenv")
    assert hashes.is_excluded("EFI/loader/random-seed")
    assert not hashes.is_excluded("notgrubenv")
    assert not hashes.is_excluded("random-seed")
    assert not hashes.is_excluded("loader/random-seed.bak")


def _link_to_a_file(path):
    path.symlink_to(path.parent / "kernel8.img")


def _link_to_a_directory(path):
    path.symlink_to(path.parent / "loader", target_is_directory=True)


@pytest.mark.parametrize("place", [_link_to_a_file, _link_to_a_directory, os.mkfifo])
def test_an_entry_that_is_no_regular_file_counts_as_added_and_is_never_stored(
    boot, tmp_path, place
):
    before = hashes.hash_boot_dir(boot)
    place(boot / "odd")
    found = hashes.hash_boot_dir(boot)
    assert hashes.compare(before, found) == hashes.Difference((), ("odd",), ())
    with pytest.raises(LimError, match="Refusing to accept odd "):
        hashes.write(tmp_path / "store", found)
    assert not (tmp_path / "store").exists()


@pytest.mark.parametrize(
    ("broken", "expected"),
    [
        ("kernel8.img", hashes.Difference(("kernel8.img",), (), ())),
        ("loader", hashes.Difference((), ("loader",), ("loader/loader.conf",))),
    ],
)
def test_a_read_error_counts_as_a_difference(boot, monkeypatch, broken, expected):
    before = hashes.hash_boot_dir(boot)
    break_reading(monkeypatch, broken)
    assert hashes.compare(before, hashes.hash_boot_dir(boot)) == expected


def test_everything_beyond_the_byte_limit_counts_as_changed(boot, monkeypatch):
    before = hashes.hash_boot_dir(boot)
    monkeypatch.setattr(hashes, "MAX_BYTES", len(b"root=/dev/mapper/root\n"))
    difference = hashes.compare(before, hashes.hash_boot_dir(boot))
    assert difference.changed == ("config.txt", "kernel8.img", "loader/loader.conf")


@pytest.mark.parametrize("twin", ["KERNEL8.IMG", "Loader"])
def test_a_folder_that_lists_a_name_twice_counts_as_added(boot, twin):
    (boot / twin).mkdir()
    difference = hashes.compare(EXPECTED, hashes.hash_boot_dir(boot))
    assert difference == hashes.Difference((), (".",), ())


def test_a_large_cmdline_is_never_read_into_memory(boot, monkeypatch):
    monkeypatch.setattr(hashes, "CHUNK_BYTES", 8)
    monkeypatch.setattr(Path, "read_bytes", lambda _path: pytest.fail("read at once"))
    assert hashes.hash_boot_dir(boot) == EXPECTED


def test_odd_file_names_are_kept_apart_printed_safely_and_stored(boot, tmp_path):
    names = ["bad\nname", "bad\\nname", "Icon\r", "\x1b[2Kname", "\u2028", "\udcff"]
    for name in names:
        (boot / name).write_bytes(name.encode(errors="surrogateescape"))
    before = hashes.hash_boot_dir(boot)
    assert len(before) == len(names) + len(EXPECTED)
    assert all(name.isprintable() for name in before)
    hashes.write(tmp_path / "store", before)
    assert hashes.read(tmp_path / "store") == before


@pytest.mark.usefixtures("fake_runner")
def test_a_name_that_fits_two_boot_files_accepts_neither(boot, tmp_path):
    root, watched = tmp_path / "root", Path("/boot/firmware")
    hash_file = watch_image(root, watched)
    for name in ("start\u200b.elf", r"start\u200b.elf"):
        (boot / name).write_bytes(b"old")
    hashes.write(hash_file, hashes.hash_boot_dir(boot))
    (boot / r"start\u200b.elf").write_bytes(b"new")
    with pytest.raises(LimError, match="fits two boot files") as refused:
        boot_files.check(root, boot, (watched / r"start\u200b.elf",))
    exact = r"start\\u200b.elf"
    assert f"write '{watched / exact}'" in str(refused.value)
    accepted = boot_files.check(root, boot, (watched / exact,)).accepted
    assert [entry["path"] for entry in accepted] == [exact]


def test_written_file_is_sha256sum_compatible(boot, tmp_path):
    target = tmp_path / "etc" / "lim" / "boot-files.sha256"
    result = hashes.hash_boot_dir(boot)
    hashes.write(target, result)
    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines == [f"{result[path]}  {path}" for path in sorted(result)]
    assert target.stat().st_mode & 0o777 == 0o644


def test_write_leaves_no_temporary_file_and_replaces_the_old_one(tmp_path):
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
