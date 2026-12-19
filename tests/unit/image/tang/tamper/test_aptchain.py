import base64
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import aptchain, command
from tests.unit.image.tang.tamper.conftest import sha

PREFIX = "deb.debian.org_debian_dists_bookworm_"
STANZA = "Package: raspi-firmware\nVersion: 1:1.2024\nSHA256: {digest}\nDescription: fw\n x\n"


def _armor(data):
    body = base64.b64encode(data).decode()
    block = "PGP PUBLIC KEY BLOCK"
    return f"-----BEGIN {block}-----\nComment: x\n\n{body}\n=abcd\n-----END {block}-----\n"


@pytest.fixture
def lists(tmp_path):
    directory = tmp_path / "var/lib/apt/lists"
    directory.mkdir(parents=True)
    keys = tmp_path / "etc/apt/trusted.gpg.d"
    keys.mkdir(parents=True)
    (keys / "debian.asc").write_text(_armor(b"binary key"))
    (keys / "raspi.gpg").write_bytes(b"raspi key")
    packages = directory / f"{PREFIX}main_binary-arm64_Packages"
    packages.write_text(STANZA.format(digest="d" * 64))
    (directory / f"{PREFIX}InRelease").write_text("clearsigned")
    return packages


def _signed(release_digest):
    return f"Origin: Debian\nSHA256:\n {release_digest} 10 main/binary-arm64/Packages\n"


@pytest.fixture
def gpgv(monkeypatch):
    seen = []

    def run(content):
        def output(argv, _stdin):
            seen.append(_keyring_bytes(argv))
            if content is None:
                raise LimError("BAD signature")
            return content.encode()

        monkeypatch.setattr(command, "output", output)

    run.seen = seen
    return run


def _keyring_bytes(argv):
    paths = [argv[index + 1] for index, part in enumerate(argv) if part == "--keyring"]
    return sorted(Path(path).read_bytes() for path in paths)


def _source(tmp_path, keyring):
    sources = tmp_path / "etc/apt/sources.list.d"
    sources.mkdir(parents=True)
    line = f"deb [signed-by={keyring}] http://deb.debian.org/debian bookworm main\n"
    (sources / "debian.list").write_text(line)


def test_a_package_listed_in_a_signed_index_is_found(tmp_path, lists, gpgv):
    gpgv(_signed(sha(lists.read_bytes())))
    assert aptchain.signed_packages(tmp_path) == {("raspi-firmware", "1:1.2024", "d" * 64)}
    assert gpgv.seen == [[b"binary key", b"raspi key"]]


def test_a_source_with_signed_by_is_checked_with_its_own_keyring_only(tmp_path, lists, gpgv):
    keyring = tmp_path / "usr/share/keyrings/debian.gpg"
    keyring.parent.mkdir(parents=True)
    keyring.write_bytes(b"debian archive key")
    _source(tmp_path, "/usr/share/keyrings/debian.gpg")
    gpgv(_signed(sha(lists.read_bytes())))
    assert aptchain.signed_packages(tmp_path) == {("raspi-firmware", "1:1.2024", "d" * 64)}
    assert gpgv.seen == [[b"debian archive key"]]


def test_a_signed_by_keyring_that_is_missing_yields_nothing(tmp_path, lists, gpgv):
    _source(tmp_path, "/usr/share/keyrings/gone.gpg")
    gpgv(_signed(sha(lists.read_bytes())))
    assert aptchain.signed_packages(tmp_path) == set()
    assert gpgv.seen == []


@pytest.mark.parametrize("content", [None, _signed("0" * 64)])
def test_a_bad_signature_or_an_unlisted_index_yields_nothing(tmp_path, lists, gpgv, content):
    gpgv(content)
    assert aptchain.signed_packages(tmp_path) == set()
