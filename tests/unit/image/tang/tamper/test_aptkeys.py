import base64

import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import aptkeys

RELEASE = "deb.debian.org_debian_dists_bookworm_InRelease"


def _armor(data):
    body = base64.b64encode(data).decode()
    block = "PGP PUBLIC KEY BLOCK"
    return f"-----BEGIN {block}-----\nComment: x\n\n{body}\n=abcd\n-----END {block}-----\n"


def _deb822(root, text):
    sources = root / "etc/apt/sources.list.d"
    sources.mkdir(parents=True)
    (sources / "debian.sources").write_text(text)


def test_dearmor_returns_the_binary_key():
    assert aptkeys.dearmor(_armor(b"binary key")) == b"binary key"


@pytest.mark.parametrize("text", ["no key here", "-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nAAAA\n"])
def test_dearmor_refuses_text_without_a_complete_block(text):
    with pytest.raises(LimError):
        aptkeys.dearmor(text)


@pytest.mark.parametrize(
    ("uri", "suite", "name"),
    [
        ("http://deb.debian.org/debian", "bookworm", RELEASE),
        ("https://deb.debian.org/debian/", "bookworm", RELEASE),
        (
            "https://user:pw@example.org/my_repo",
            "stable",
            "example.org_my%5frepo_dists_stable_InRelease",
        ),
    ],
)
def test_release_name_matches_the_apt_lists_file_name(uri, suite, name):
    assert aptkeys.release_name(uri, suite) == name


def test_an_inline_deb822_key_pins_its_release(tmp_path):
    key = _armor(b"inline key").strip().replace("\n\n", "\n.\n").replace("\n", "\n ")
    _deb822(
        tmp_path,
        f"Types: deb\nURIs: http://deb.debian.org/debian\nSuites: bookworm\nSigned-By:\n {key}\n",
    )
    pinned = aptkeys.pinned(tmp_path, tmp_path)
    assert [path.read_bytes() for path in pinned[RELEASE]] == [b"inline key"]


@pytest.mark.parametrize(
    "extra",
    ["Enabled: no\nSigned-By: /usr/share/keyrings/x.gpg\n", "Signed-By: 0123456789ABCDEF\n"],
)
def test_a_disabled_or_fingerprint_only_source_pins_nothing(tmp_path, extra):
    _deb822(tmp_path, f"Types: deb\nURIs: http://deb.debian.org/debian\nSuites: bookworm\n{extra}")
    assert aptkeys.pinned(tmp_path, tmp_path) == {}
