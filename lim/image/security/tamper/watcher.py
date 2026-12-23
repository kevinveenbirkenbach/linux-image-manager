import json
import os
import re
from itertools import accumulate
from pathlib import Path

from lim.core.errors import LimError
from lim.image.security.tamper import command
from lim.image.security.tamper.settings import under

SENDER = Path("/usr/lib/lim/watcher-send")
TRANSPORT_CONFIG = Path("/etc/lim/tang/transport-config")
TRANSPORT_DIGEST = Path("/run/lim/transport-config.sha256")
DIGEST_KEY = "transport_config_sha256"
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")
KINDS = ("tamper", "failed-update", "confirm")
PATHS_LIMIT = 16384


def _capped(paths: list[str]) -> list[str]:
    # Exception: the watcher refuses a line over 64 KiB, so a boot partition flooded with files
    # would keep its tamper report from marking the server as lost.
    sizes = accumulate(len(json.dumps(path)) for path in paths)
    kept = [path for path, size in zip(paths, sizes, strict=True) if size <= PATHS_LIMIT]
    return kept if len(kept) == len(paths) else [*kept, f"and {len(paths) - len(kept)} more"]


def send(root: Path, kind: str, payload: dict) -> None:
    if kind not in KINDS:
        raise LimError(f"Unknown watcher report kind {kind!r}.")
    sender = under(root, SENDER)
    if not sender.is_file() or not os.access(sender, os.X_OK):
        raise LimError(
            f"{SENDER} is missing or not executable, so the {kind} report was not sent; "
            "install the watcher of requirement 004."
        )
    if "paths" in payload:
        payload = {**payload, "paths": _capped(payload["paths"])}
    command.output([str(sender), kind], json.dumps(payload, sort_keys=True).encode())


def used_transport(root: Path) -> dict[str, str]:
    path = under(root, TRANSPORT_DIGEST)
    if not path.exists() and not under(root, TRANSPORT_CONFIG).exists():
        return {}
    try:
        digest = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise LimError(
            f"{path} is not readable, so the boot check cannot name the transport config "
            f"this boot used: {exc}"
        ) from exc
    if not DIGEST_PATTERN.fullmatch(digest):
        raise LimError(f"{path} holds no sha256 hex digest.")
    return {DIGEST_KEY: digest}
