import pytest

from tests.e2e.image.guided.initramfs import CPIO_END, CPIO_START, archives

EARLY = CPIO_START + b"early genet.ko.xz" + CPIO_END + bytes(300)
MAIN = b"\x28\xb5\x2f\xfd main"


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
