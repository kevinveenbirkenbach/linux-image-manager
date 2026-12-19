import json
import os
from pathlib import Path

from lim.core.errors import LimError
from lim.image.security.tamper import command
from lim.image.security.tamper.settings import under

SENDER = Path("/usr/lib/lim/watcher-send")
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
