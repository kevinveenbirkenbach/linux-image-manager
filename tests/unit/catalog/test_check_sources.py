import importlib.util
import ssl
import threading
import urllib.error
from pathlib import Path

import pytest

from tests.unit.catalog._publisher import Publisher

SCRIPT = Path(__file__).resolve().parents[3] / ".github" / "scripts" / "check_sources.py"
SPEC = importlib.util.spec_from_file_location("check_sources", SCRIPT)
check_sources = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_sources)

DIGEST = "a" * 64
IMAGE = b"image content"
TIMEOUT = 0.3


@pytest.fixture
def publisher():
    server = Publisher(delay=TIMEOUT * 2)
    server.files["/image"] = IMAGE
    thread = threading.Thread(target=server.serve_forever, args=(0.01,))
    thread.start()
    yield server
    server.shutdown()
    thread.join()
    server.server_close()


@pytest.fixture
def source(publisher):
    def build(path, **changes):
        fields = {
            "name": f"entry {path}",
            "url": publisher.url(path),
            "smallest_bytes": len(IMAGE),
            "checksum": None,
            "signed": False,
        }
        return check_sources.Source(**{**fields, **changes})

    return build


def survey(*sources):
    return check_sources.survey(list(sources), pause=0, timeout=TIMEOUT)


def test_a_good_file_passes_with_one_request_for_one_byte(publisher, source):
    assert survey(source("/image")) == {}
    assert publisher.requests == {"/image": 1}
    assert publisher.ranges == {"/image": "bytes=0-0"}


def test_a_dead_address_is_named_after_three_tries_with_a_pause(publisher, source, monkeypatch):
    pauses = []
    monkeypatch.setattr(check_sources.time, "sleep", pauses.append)
    sources = [source("/image"), source("/gone")]
    dead = check_sources.survey(sources, pause=7, timeout=TIMEOUT)
    assert list(dead) == ["entry /gone"]
    assert dead["entry /gone"].startswith(f"refused: {publisher.url('/gone')}: HTTP Error 404")
    assert publisher.requests == {"/image": 1, "/gone": 3}
    assert pauses == [7, 7]


@pytest.mark.parametrize(
    ("codes", "moved"), [((301,), True), ((302,), False), ((301, 302), True), ((302, 301), False)]
)
def test_a_moved_file_passes_and_only_a_permanent_move_is_told(
    publisher, source, capsys, codes, moved
):
    hops = ["/old", *[f"/hop{number}" for number in range(1, len(codes))], "/image"]
    for code, start, end in zip(codes, hops, hops[1:], strict=False):
        publisher.redirects[start] = (code, publisher.url(end))
    assert survey(source("/old")) == {}
    told = f"moved for good to {publisher.url(hops[1])}\n" in capsys.readouterr().out
    assert told is moved


def test_a_file_moved_to_a_web_page_is_wrong(publisher, source):
    publisher.redirects["/old"] = (302, publisher.url("/shop"))
    publisher.files["/shop"] = b"<html>" + IMAGE
    publisher.web_pages.add("/shop")
    dead = survey(source("/old"))["entry /old"]
    assert dead.startswith("wrong: ")
    assert "web page" in dead


def test_a_mirror_that_is_slow_twice_stays_green(publisher, source):
    publisher.slow_answers["/image"] = 2
    assert survey(source("/image")) == {}
    assert publisher.requests["/image"] == 3


def test_a_mirror_that_never_answers_in_time_is_unreachable(publisher, source):
    publisher.slow_answers["/image"] = 3
    dead = survey(source("/image"))["entry /image"]
    assert dead.startswith("unreachable: ")
    assert "timed out" in dead


def test_a_host_that_takes_no_connection_or_talks_no_http_is_unreachable(publisher, source):
    publisher.garbled.add("/image")
    assert survey(source("/image"))["entry /image"].startswith("unreachable: ")
    publisher.server_close()
    assert survey(source("/image"))["entry /image"].startswith("unreachable: ")


@pytest.mark.parametrize(
    "url",
    ["downloads.example.org/x.iso", "http://[bad/x.iso", "http://127.0.0.1:9/Release 9.0/x.iso"],
)
def test_a_malformed_address_is_wrong_and_the_rest_is_still_asked(source, url):
    dead = survey(source("/image", name="broken", url=url), source("/gone"))
    assert dead["broken"].startswith(f"wrong: {url}: ")
    assert "entry /gone" in dead


def test_a_certificate_nobody_vouches_for_is_untrusted():
    error = urllib.error.URLError(ssl.SSLCertVerificationError("self-signed certificate"))
    assert check_sources.failure_word(error) == "untrusted"


def test_a_wrong_sized_file_is_wrong(publisher, source):
    dead = survey(source("/image", smallest_bytes=len(IMAGE) + 1))["entry /image"]
    assert f"serves {len(IMAGE)} bytes" in dead
    publisher.files["/sizeless"] = b""
    publisher.sizeless.add("/sizeless")
    assert "does not tell the size" in survey(source("/sizeless"))["entry /sizeless"]


def test_a_signed_entry_dies_with_its_signature(publisher, source):
    signed = source("/image", signed=True)
    signature = publisher.url("/image.sig")
    assert survey(signed)["entry /image"].startswith(f"refused: {signature}: ")
    publisher.files["/image.sig"] = b""
    assert survey(signed)["entry /image"].startswith(f"wrong: {signature}: ")
    publisher.files["/image.sig"] = b"signature"
    assert survey(signed) == {}


@pytest.mark.parametrize(("algorithm", "digest"), [("sha256", DIGEST), ("sha512", "C" * 128)])
def test_the_publisher_must_list_the_pinned_checksum(publisher, source, capsys, algorithm, digest):
    listed = publisher.url(f"/image.{algorithm}")
    pinned = source("/image", checksum=digest)
    publisher.files[f"/image.{algorithm}"] = f"{digest.lower()}  image\n".encode()
    assert survey(pinned) == {}
    assert f"publisher lists the pinned {algorithm}" in capsys.readouterr().out
    publisher.files[f"/image.{algorithm}"] = f"{'b' * len(digest)}  image\n".encode()
    assert survey(pinned)["entry /image"].startswith(f"wrong: {listed}: lists ")


@pytest.mark.parametrize(
    ("content", "web_page"),
    [(None, False), (b"no digest here", False), (f"<html>{'b' * 64}".encode(), True)],
)
def test_a_publisher_without_a_checksum_is_told_but_not_dead(
    publisher, source, capsys, content, web_page
):
    if content is not None:
        publisher.files["/image.sha256"] = content
    if web_page:
        publisher.web_pages.add("/image.sha256")
    assert survey(source("/image", checksum=DIGEST)) == {}
    assert "to compare" in capsys.readouterr().out


def test_a_checksum_file_that_fails_for_now_is_no_missing_file(publisher, source):
    publisher.errors["/image.sha256"] = 503
    pinned = source("/image", checksum=DIGEST)
    assert survey(pinned)["entry /image"].startswith(f"refused: {publisher.url('/image.sha256')}")
    del publisher.errors["/image.sha256"]
    publisher.slow_answers["/image.sha256"] = 3
    assert survey(pinned)["entry /image"].startswith("unreachable: ")


@pytest.mark.parametrize(("path", "code"), [("/image", 0), ("/gone", 1)])
def test_the_run_ends_red_with_one_line_per_dead_entry(source, monkeypatch, capsys, path, code):
    monkeypatch.setattr(check_sources, "all_sources", lambda: [source(path)])
    monkeypatch.setattr(check_sources, "PAUSE_SECONDS", 0)
    assert check_sources.main() == code
    assert capsys.readouterr().out.count("::error::entry /gone: refused: ") == code
