from pathlib import Path

import pytest

from tests.e2e.image.guided.initramfs import (
    CPIO_END,
    CPIO_START,
    Initramfs,
    archives,
    is_private_part_of,
)

EARLY = CPIO_START + b"early genet.ko.xz" + CPIO_END + bytes(300)
MAIN = b"\x28\xb5\x2f\xfd main"
RSA = b"\0\0\0\x07ssh-rsa"
ED25519 = b"\0\0\0\x0bssh-ed25519\0\0\0"
OWN, OTHER, SECRET = b"o" * 32, b"x" * 32, b"s" * 32


class OneTable(Initramfs):
    def names(self) -> set[str]:
        return {"cryptroot/crypttab"}

    def content(self, name: str) -> bytes:
        return {"cryptroot/crypttab": b"root UUID=own none luks,initramfs\n"}[name]


@pytest.mark.parametrize(
    ("initramfs", "parts"),
    [
        (MAIN, [MAIN]),
        (EARLY + MAIN, [EARLY + MAIN, MAIN]),
        (EARLY + EARLY + MAIN, [EARLY + EARLY + MAIN, EARLY + MAIN, MAIN]),
        (EARLY, [EARLY]),
    ],
    ids=["main only", "early and main", "two early ones", "not compressed"],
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


def test_an_initramfs_opens_only_the_disk_that_its_crypttab_names():
    initramfs = OneTable(Path("initramfs8"), Path("modules"))
    initramfs.assert_opens("own", ("cryptroot/crypttab",))
    with pytest.raises(AssertionError, match="initramfs8 opens another disk"):
        initramfs.assert_opens("other", ("cryptroot/crypttab",))
    with pytest.raises(AssertionError, match="initramfs8 lacks conf/crypttab"):
        initramfs.assert_opens("own", ("conf/crypttab",))
