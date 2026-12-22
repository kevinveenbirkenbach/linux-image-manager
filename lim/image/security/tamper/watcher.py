import json
import os
import re
from pathlib import Path

from lim.core.errors import LimError
from lim.image.security.tamper import command
from lim.image.security.tamper.settings import under

SENDER = Path("/usr/lib/lim/watcher-send")
TRANSPORT_DIGEST = Path("/run/lim/transport-config.sha256")
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")
KINDS = ("tamper", "failed-update", "confirm")


def send(root: Path, kind: str, payload: dict) -> None:
    if kind not in KINDS:
        raise LimError(f"Unknown watcher report kind {kind!r}.")
    sender = under(root, SENDER)
    if not sender.is_file() or not os.access(sender, os.X_OK):
        raise LimError(
            f"{SENDER} is missing or not executable, so the {kind} report was not sent; "
            "install the watcher of requirement 004."
        )
    command.output([str(sender), kind], json.dumps(payload, sort_keys=True).encode())


def transport_digest(root: Path) -> str:
    path = under(root, TRANSPORT_DIGEST)
    try:
        digest = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise LimError(
            f"{path} is not readable, so the boot check cannot name the transport config "
            f"this boot used: {exc}"
        ) from exc
    if not DIGEST_PATTERN.fullmatch(digest):
        raise LimError(f"{path} holds no sha256 hex digest.")
    return digest
