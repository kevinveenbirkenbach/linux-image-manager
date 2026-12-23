import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPException, HTTPResponse, InvalidURL
from unittest import mock

from lim import catalog
from lim.core import ui
from lim.image.acquire import choosers
from lim.image.acquire.verify import ALGORITHM_BY_DIGEST_LENGTH
from lim.image.plan import ImagePlan

ATTEMPTS = 3
PAUSE_SECONDS = 60
TIMEOUT_SECONDS = 15
SMALLEST_IMAGE_BYTES = 100 * 1024 * 1024
SMALLEST_FILE_BYTES = 1
CHECKSUM_FILE_BYTES = 4096
NO_SUCH_FILE = (403, 404, 410)
PERMANENT_REDIRECTS = (301, 308)
MEBIBYTE = 1024 * 1024


class SourceError(Exception):
    def __init__(self, word: str, url: str, reason: object) -> None:
        super().__init__(f"{word}: {url}: {reason}")
        self.status = getattr(reason, "code", None)


class MenuError(Exception):
    def __init__(self, options: list[str]) -> None:
        super().__init__("the menu asks for a pick")
        self.options = options


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    smallest_bytes: int
    checksum: str | None
    signed: bool


class PermanentMoves(urllib.request.HTTPRedirectHandler):
    def __init__(self) -> None:
        self.only_permanent = True
        self.target: str | None = None

    def redirect_request(self, *redirect: object) -> urllib.request.Request | None:
        _request, _body, code, _message, _headers, target = redirect
        self.only_permanent = self.only_permanent and code in PERMANENT_REDIRECTS
        if self.only_permanent:
            self.target = target
        return super().redirect_request(*redirect)


def offered_images(picks: tuple[str, ...]) -> list[tuple[str, ImagePlan]]:
    unused = list(picks)

    def pick(_prompt: str, options: list[str]) -> str:
        if not unused:
            raise MenuError(options)
        return unused.pop(0)

    plan = ImagePlan()
    try:
        with (
            mock.patch.object(choosers, "_choose", pick),
            mock.patch.object(ui, "confirm", return_value=True),
        ):
            choosers.choose_linux_image(plan)
    except MenuError as menu:
        return [image for option in menu.options for image in offered_images((*picks, option))]
    return [(" ".join(picks), plan)]


def all_sources() -> list[Source]:
    names: dict[tuple[str, str | None, bool], list[str]] = {}
    for name, plan in offered_images(()):
        signed = plan.signing_key_fingerprint is not None
        names.setdefault((plan.download_url, plan.image_checksum, signed), []).append(name)
    script = catalog.retroflag_script()
    return [
        *[
            Source(", ".join(entries), url, SMALLEST_IMAGE_BYTES, checksum, signed)
            for (url, checksum, signed), entries in names.items()
        ],
        Source(
            "retroflag script", script["url"], SMALLEST_FILE_BYTES, script["sha256"], signed=False
        ),
    ]


def failure_word(error: Exception) -> str:
    if isinstance(error, urllib.error.HTTPError):
        return "refused"
    if isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError):
        return "untrusted"
    if isinstance(error, (ValueError, InvalidURL)):
        return "wrong"
    return "unreachable"


@contextmanager
def answer(
    url: str, headers: dict[str, str], moves: PermanentMoves, timeout: float
) -> Iterator[HTTPResponse]:
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.build_opener(moves).open(request, timeout=timeout) as response:
            yield response
    except (OSError, HTTPException, ValueError) as error:
        raise SourceError(failure_word(error), url, error) from error


def is_web_page(response: HTTPResponse) -> bool:
    return response.headers.get_content_type() == "text/html"


def served_bytes(response: HTTPResponse) -> int | None:
    total = response.headers.get("Content-Range", "").rpartition("/")[2]
    size = total or response.headers.get("Content-Length", "")
    return int(size) if size.isdigit() else None


def ask(url: str, smallest_bytes: int, timeout: float) -> str:
    moves = PermanentMoves()
    with answer(url, {"Range": "bytes=0-0"}, moves, timeout) as response:
        web_page = is_web_page(response)
        size = served_bytes(response)
    if web_page:
        raise SourceError("wrong", url, "answers with a web page, not with a file")
    if size is None:
        raise SourceError("wrong", url, "does not tell the size of its file")
    if size < smallest_bytes:
        raise SourceError("wrong", url, f"serves {size} bytes, expected at least {smallest_bytes}")
    moved = f", moved for good to {moves.target}" if moves.target else ""
    return f"{size / MEBIBYTE:.1f} MiB{moved}"


def compare_checksum(image_url: str, checksum: str, timeout: float) -> str:
    algorithm = ALGORITHM_BY_DIGEST_LENGTH[len(checksum)]
    url = f"{image_url}.{algorithm}"
    try:
        with answer(url, {}, PermanentMoves(), timeout) as response:
            listing = response.read(CHECKSUM_FILE_BYTES).decode(errors="replace")
            web_page = is_web_page(response)
    except SourceError as error:
        if error.status in NO_SUCH_FILE:
            return f"no {algorithm} file to compare ({error.status})"
        raise
    published = re.findall(rf"\b[0-9a-f]{{{len(checksum)}}}\b", listing.lower())
    if web_page or not published:
        return f"no {algorithm} in the file to compare"
    if checksum.lower() not in published:
        raise SourceError("wrong", url, f"lists {', '.join(published)}, lim pins {checksum}")
    return f"publisher lists the pinned {algorithm}"


def check(source: Source, timeout: float) -> str:
    notes = [ask(source.url, source.smallest_bytes, timeout)]
    if source.signed:
        ask(f"{source.url}.sig", SMALLEST_FILE_BYTES, timeout)
        notes.append("signature answers")
    if source.checksum is not None:
        notes.append(compare_checksum(source.url, source.checksum, timeout))
    return ", ".join(notes)


def problem(source: Source, timeout: float) -> str | None:
    try:
        note = check(source, timeout)
    except SourceError as error:
        print(f"{source.name}: {error}", flush=True)
        return str(error)
    print(f"{source.name}: good: {source.url}: {note}", flush=True)
    return None


def survey(sources: list[Source], pause: float, timeout: float) -> dict[str, str]:
    dead: dict[str, str] = {}
    waiting = sources
    for attempt in range(1, ATTEMPTS + 1):
        print(f"Try {attempt} of {ATTEMPTS}: {len(waiting)} files", flush=True)
        found = {source.name: problem(source, timeout) for source in waiting}
        dead = {name: reason for name, reason in found.items() if reason is not None}
        waiting = [source for source in waiting if source.name in dead]
        if not waiting:
            break
        if attempt < ATTEMPTS:
            time.sleep(pause)
    return dead


def main() -> int:
    dead = survey(all_sources(), PAUSE_SECONDS, TIMEOUT_SECONDS)
    for name, reason in dead.items():
        print(f"::error::{name}: {reason}")
    return 1 if dead else 0


if __name__ == "__main__":
    sys.exit(main())
