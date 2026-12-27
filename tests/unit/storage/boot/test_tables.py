import stat

import pytest

from lim.core.errors import LimError
from lim.storage import tables
from lim.storage.undo import Undo

FSTAB = """\
# made by hand
UUID=root / ext4 defaults 0 1

/dev/mapper/data   /media/data btrfs   compress=zstd,noatime   0       2
"""
ROW = ["/dev/mapper/data", "/media/data", "btrfs", "compress=zstd,noatime", "0", "2"]


def test_an_upgraded_line_keeps_its_options_and_every_other_line():
    changed = tables.upgraded(FSTAB, ROW, ROW, "nofail", tables.LINE_FEED)
    assert changed.splitlines()[:3] == FSTAB.splitlines()[:3]
    assert changed.splitlines()[3] == (
        "/dev/mapper/data /media/data btrfs compress=zstd,noatime,nofail 0 2"
    )


@pytest.mark.parametrize("options", ["noauto", "nofail,ro,x-systemd.device-timeout=5"])
def test_a_line_that_needs_nothing_stays_as_it_is(options):
    row = ["/dev/mapper/data", "/media/data", "btrfs", options, "0", "2"]
    text = "  ".join(row) + "\n"
    assert (
        tables.upgraded(text, row, row, "nofail,x-systemd.device-timeout=90s", tables.LINE_FEED)
        == text
    )


def test_a_line_with_nofail_still_gets_the_order_it_lacks():
    row = ["/dev/mapper/data", "/media/data", "btrfs", "defaults,nofail", "0", "2"]
    changed = tables.upgraded(" ".join(row), row, row, tables.SURVIVES_FSTAB, tables.LINE_FEED)
    assert changed.split()[3] == f"defaults,{tables.SURVIVES_FSTAB}"


def test_a_crypttab_line_without_options_gets_them():
    row = ["data", "UUID=1", "/key"]
    assert (
        tables.upgraded("data UUID=1 /key", row, row, "nofail", tables.LINE_END)
        == "data UUID=1 /key nofail"
    )


def test_a_line_after_a_lone_carriage_return_is_upgraded_too():
    row = tables.rows("# note\rdata UUID=1 /key luks\r\n")[0]
    changed = tables.upgraded(
        "# note\rdata UUID=1 /key luks\r\n", row, row, "nofail", tables.LINE_END
    )
    assert changed == "# note\rdata UUID=1 /key luks,nofail\r\n"


@pytest.mark.parametrize("hidden", ["\r", "\0"])
def test_a_comment_in_fstab_goes_on_after_a_carriage_return_or_a_zero_byte(hidden):
    text = f"# old{hidden}UUID=1 /data ext4 ro 0 2\nUUID=2 /b ext4 ro 0 2\r\n"
    assert tables.fstab_rows(text, ["UUID=1", "UUID=2"]) == [
        ["UUID=2", "/b", "ext4", "ro", "0", "2"]
    ]
    assert tables.folders(text) == {"/b"}


def test_an_fstab_line_with_a_carriage_return_inside_is_upgraded_too():
    text = "# note\nUUID=1 /data ext4\rro 0 2\n"
    [row] = tables.fstab_rows(text, ["UUID=1"])
    changed = tables.upgraded(text, row, row, "nofail", tables.LINE_FEED)
    assert changed == "# note\nUUID=1 /data ext4 ro,nofail 0 2\n"


def test_an_fstab_line_that_a_comment_repeats_is_upgraded_and_the_comment_stays():
    comment = "# old\rUUID=1 /data ext4 ro 0 2\n"
    text = f"{comment}UUID=1 /data ext4\rro 0 2\n"
    [row] = tables.fstab_rows(text, ["UUID=1"])
    changed = tables.upgraded(text, row, row, "nofail", tables.LINE_FEED)
    assert changed == f"{comment}UUID=1 /data ext4 ro,nofail 0 2\n"


def test_an_order_of_the_user_does_not_replace_the_order_before_local_fs():
    options = "nofail,x-systemd.before=smbd.service,x-systemd.device-timeout=5"
    row = ["/dev/mapper/data", "/media/data", "btrfs", options, "0", "2"]
    changed = tables.upgraded(" ".join(row), row, row, tables.SURVIVES_FSTAB, tables.LINE_FEED)
    assert changed.split()[3] == f"{options},x-systemd.before=local-fs.target"


@pytest.mark.parametrize(
    ("options", "used"),
    [
        (f"defaults,noauto,{tables.SURVIVES_FSTAB}", []),
        (
            "nofail,ro,subvol=@my\\040data,X-mount.subdir=a",
            ["ro", "subvol=@my data", "X-mount.subdir=a"],
        ),
        ("", []),
    ],
)
def test_only_the_options_of_the_mount_itself_are_used_for_a_mount(options, used):
    assert tables.mount_options(["/dev/mapper/data", "/media/data", "btrfs", options]) == used


def test_an_appended_line_does_not_join_an_unfinished_last_line():
    assert tables.appended("last", "new") == "last\nnew\n"
    assert tables.appended("", "new") == "new\n"


@pytest.fixture
def table(tmp_path):
    path = tmp_path / "fstab"
    path.write_text(FSTAB)
    path.chmod(0o644)
    return path


def test_a_changed_table_keeps_its_mode_and_comes_back_byte_for_byte(table):
    undo = Undo()
    tables.change(table, lambda text: tables.appended(text, "new"), undo)
    assert table.read_text() == f"{FSTAB}new\n"
    assert stat.S_IMODE(table.stat().st_mode) == 0o644

    assert undo.run() == []
    assert table.read_text() == FSTAB
    assert [path.name for path in table.parent.iterdir()] == ["fstab"]


def test_a_table_in_another_encoding_and_with_other_line_ends_keeps_every_byte(table):
    old = b"# Sch\xfcssel\r\n/dev/mapper/data /media/data btrfs ro 0 2\r\nlast"
    table.write_bytes(old)
    row = ["/dev/mapper/data", "/media/data", "btrfs", "ro", "0", "2"]
    undo = Undo()
    tables.change(
        table, lambda text: tables.upgraded(text, row, row, "nofail", tables.LINE_FEED), undo
    )
    assert table.read_bytes() == old.replace(b"btrfs ro", b"btrfs ro,nofail")
    assert undo.run() == []
    assert table.read_bytes() == old


def test_an_unchanged_table_is_not_written(table):
    before = table.stat().st_ino
    tables.change(table, lambda text: text, Undo())
    assert table.stat().st_ino == before


def test_a_table_lim_made_is_removed_again(tmp_path):
    undo = Undo()
    tables.change(tmp_path / "crypttab", lambda text: tables.appended(text, "new"), undo)
    assert undo.run() == []
    assert not (tmp_path / "crypttab").exists()


def test_a_link_to_a_table_that_is_not_there_yet_survives_the_undo(tmp_path):
    link, target = tmp_path / "crypttab", tmp_path / "crypttab.local"
    link.symlink_to(target)
    undo = Undo()
    tables.change(link, lambda text: tables.appended(text, "new"), undo)
    assert target.read_text() == "new\n"
    assert undo.run() == []
    assert link.is_symlink()
    assert not target.exists()


def test_undo_leaves_lines_somebody_else_added_meanwhile(table):
    undo = Undo()
    tables.change(table, lambda text: tables.appended(text, "new"), undo)
    table.write_text("rewritten by hand\n")
    left = undo.run()
    assert "changed by somebody else" in left[0]
    assert table.read_text() == "rewritten by hand\n"


def test_a_failed_write_leaves_the_table_and_no_copy(table, monkeypatch):
    monkeypatch.setattr(tables.os, "fsync", lambda _fd: (_ for _ in ()).throw(LimError("full")))
    with pytest.raises(LimError, match="full"):
        tables.change(table, lambda text: tables.appended(text, "new"), Undo())
    assert table.read_text() == FSTAB
    assert [path.name for path in table.parent.iterdir()] == ["fstab"]
