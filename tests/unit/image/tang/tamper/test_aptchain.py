import base64
import shutil
from pathlib import Path

import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import apt, aptchain, command
from tests.unit.image.tang.tamper.conftest import cached_package, sha

VERIFIERS = Path(__file__).parents[1] / "fixtures" / "verifiers"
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
        monkeypatch.setattr(shutil, "which", lambda _tool: "/usr/bin/gpgv")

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


@pytest.mark.usefixtures("lists")
@pytest.mark.parametrize("content", [None, _signed("0" * 64)])
def test_a_bad_signature_or_an_unlisted_index_yields_nothing(tmp_path, gpgv, content):
    gpgv(content)
    assert aptchain.signed_packages(tmp_path) == set()


@pytest.fixture
def installed(tmp_path, monkeypatch):
    def install(tools):
        directory = tmp_path / "bin"
        directory.mkdir()
        for tool in tools:
            (directory / tool).symlink_to(VERIFIERS / tool)
        monkeypatch.setenv("PATH", str(directory))

    return install


@pytest.mark.parametrize("tools", [("gpgv",), ("sqv",), ("gpgv", "sqv")])
def test_the_tool_the_system_has_checks_the_signature(tmp_path, lists, installed, tools):
    installed(tools)
    release = lists.with_name(f"{PREFIX}InRelease")
    release.write_text(_signed(sha(lists.read_bytes())))
    assert aptchain.signed_packages(tmp_path) == {("raspi-firmware", "1:1.2024", "d" * 64)}


@pytest.mark.parametrize("name", ["a.gpg", "z.gpg"])
def test_a_keyring_that_sqv_cannot_read_does_not_hide_the_others(tmp_path, lists, installed, name):
    installed(("sqv",))
    (tmp_path / "etc/apt/trusted.gpg.d" / name).write_text("unreadable")
    lists.with_name(f"{PREFIX}InRelease").write_text(_signed(sha(lists.read_bytes())))
    assert aptchain.signed_packages(tmp_path) == {("raspi-firmware", "1:1.2024", "d" * 64)}


@pytest.mark.parametrize("tool", ["gpgv", "sqv"])
def test_the_text_a_failed_check_leaves_behind_is_not_read(tmp_path, lists, installed, capfd, tool):
    installed((tool,))
    release = lists.with_name(f"{PREFIX}InRelease")
    release.write_text("forged\n" + _signed(sha(lists.read_bytes())))
    assert aptchain.signed_packages(tmp_path) == set()
    assert f"{release.name} fails its signature check: {tool} " in capfd.readouterr().err


def test_without_any_tool_the_check_says_so_and_does_not_pass(tmp_path, lists, installed, capfd):
    package = cached_package(tmp_path, "/var/cache/apt/archives/fw.deb", b"archive")
    lists.write_text(STANZA.format(digest=package.sha256))
    installed(())
    assert not apt.verifier(tmp_path)(package)
    error = capfd.readouterr().err
    assert "neither gpgv nor sqv is installed" in error
    assert "fails its signature check" not in error
