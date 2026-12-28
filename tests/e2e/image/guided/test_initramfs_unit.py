from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.e2e.image.guided._initramfs import (
    CPIO_START,
    Initramfs,
    archives,
    is_private_part_of,
)

NAMED_END = b"TRAILER!!!\0"
EARLY = CPIO_START + b"genet.ko.xz0000000B00000000" + NAMED_END + bytes(300)
BY_BSDTAR = EARLY.replace(b"0B", b"0b")
BUSYBOX = CPIO_START + b"busybox " + NAMED_END + EARLY
MAIN = b"\x28\xb5\x2f\xfd main"
RSA = b"\0\0\0\x07ssh-rsa"
ED25519 = b"\0\0\0\x0bssh-ed25519\0\0\0"
OWN, OTHER, SECRET = b"o" * 32, b"x" * 32, b"s" * 32
ROW = "linux-image-manager-own UUID=own none luks,initramfs\n"


@dataclass(frozen=True)
class OneTable(Initramfs):
    table: str

    def names(self) -> set[str]:
        return {"cryptroot/crypttab"}

    def content(self, name: str) -> bytes:
        return {"cryptroot/crypttab": self.table.encode()}[name]


@dataclass(frozen=True)
class OneAddress(Initramfs):
    address: str

    def content(self, name: str) -> bytes:
        return {"etc/tor/onion/hostname": f"{self.address}\n".encode()}[name]


@pytest.mark.parametrize(
    ("initramfs", "parts"),
    [
        (MAIN, [MAIN]),
        (EARLY + MAIN, [EARLY + MAIN, MAIN]),
        (EARLY + EARLY + MAIN, [EARLY + EARLY + MAIN, EARLY + MAIN, MAIN]),
        (EARLY, [EARLY]),
        (BY_BSDTAR + MAIN, [BY_BSDTAR + MAIN, MAIN]),
        (BUSYBOX, [BUSYBOX]),
    ],
    ids=["main only", "early, main", "two early", "not compressed", "bsdtar", "busybox"],
)
def test_the_main_archive_is_found_behind_the_early_ones(initramfs, parts):
    assert archives(initramfs) == parts


@pytest.mark.parametrize(
    ("public", "private"),
    [(RSA + OWN, RSA + OWN + SECRET), (ED25519 + b" " + OWN, ED25519 + b"@" + SECRET + OWN)],
    ids=["rsa", "ed25519"],
)
def test_a_dropbear_key_belongs_only_to_its_own_public_part(public, private):
    assert is_private_part_of(public, private)
    assert not is_private_part_of(public.replace(OWN, OTHER), private)
    assert not is_private_part_of(public, MAIN + private)


def one_table(table):
    return OneTable(Path("initramfs8"), Path("modules"), table)


@pytest.mark.parametrize("before", ["", "\n# linux-image-manager-other UUID=other\n"])
def test_an_initramfs_opens_the_disk_that_its_crypttab_names(before):
    initramfs = one_table(before + ROW)
    initramfs.assert_opens("own", ("cryptroot/crypttab",))
    with pytest.raises(AssertionError, match="initramfs8 lacks conf/crypttab"):
        initramfs.assert_opens("own", ("conf/crypttab",))


@pytest.mark.parametrize(
    "table",
    [
        ROW.replace("own", "other"),
        f"# {ROW}" + ROW.replace("own", "other"),
        ROW.replace("linux-image-manager-own", "root"),
        ROW + ROW.replace("own", "other"),
        "",
    ],
    ids=["another disk", "own disk in a comment", "another name", "a second disk", "no disk"],
)
def test_an_initramfs_that_does_not_open_exactly_this_disk_is_refused(table):
    with pytest.raises(AssertionError, match="initramfs8 opens another disk"):
        one_table(table).assert_opens("own", ("cryptroot/crypttab",))


def test_an_initramfs_that_answers_at_another_address_than_the_saved_one_is_refused(tmp_path):
    held, other = f"{'a' * 56}.onion", f"{'b' * 56}.onion"
    initramfs = OneAddress(tmp_path / "initramfs-linux.img", tmp_path, held)
    initramfs.assert_answers_at(held)
    refusal = f"answers at '{held}', the saved record names '{other}'"
    with pytest.raises(AssertionError, match=refusal):
        initramfs.assert_answers_at(other)
