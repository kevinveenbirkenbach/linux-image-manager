import os
import platform
import shutil
from pathlib import Path

import pytest

from lim.image.security.tamper import records
from lim.image.security.tang import hashes
from tests.e2e.image.flow.packages import _system

TOOLS = ("bash", "chroot", "curl", "debootstrap", "gpg", "gpgv", "tar", "unshare", "zstd")
KEYRINGS = tuple(
    Path("/usr/share/keyrings", name) for name in ("debian-archive-keyring.gpg", "archlinux.gpg")
)

pytestmark = [
    pytest.mark.e2e_root,
    pytest.mark.e2e_net,
    pytest.mark.skipif(
        os.geteuid() != 0
        or platform.machine() != "x86_64"
        or any(shutil.which(tool) is None for tool in TOOLS)
        or not all(keyring.is_file() for keyring in KEYRINGS),
        reason=f"needs root on x86_64, {', '.join(TOOLS)}, {' and '.join(map(str, KEYRINGS))}",
    ),
]


@pytest.fixture(scope="module", params=sorted(_system.INSTALLS))
def system(request, tmp_path_factory):
    with _system.built(request.param, tmp_path_factory.mktemp(request.param)) as system:
        yield system


@pytest.fixture
def watched(system):
    system.watch()
    return system


def test_a_kernel_from_a_package_refreshes_the_list_without_a_report(watched):
    before = watched.listed()
    watched.install_the_kernel()
    after = watched.listed()
    changed = hashes.compare(before, after).changed
    assert changed == tuple(sorted(path.name for path in watched.from_packages()))
    assert after == hashes.hash_boot_dir(watched.boot)
    assert watched.reported() == []
    assert records.every(watched.root) == ()


def test_a_boot_file_changed_by_hand_is_reported_and_never_taken_over(watched):
    before = watched.listed()
    (watched.boot / "config.txt").write_text("changed by hand\n")
    watched.install_the_kernel()
    assert _system.OLDER not in [path.read_bytes() for path in watched.from_packages()]
    assert watched.reported() == [("tamper", ["config.txt"])]
    assert watched.listed() == before
