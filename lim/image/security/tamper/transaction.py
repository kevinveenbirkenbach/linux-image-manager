import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from lim.core.errors import LimError
from lim.image.security.tamper import apt, pacman, records, verdict, watcher
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tamper.settings import Settings, under
from lim.image.security.tang import hashes

ADAPTERS: dict[str, ModuleType] = {"apt": apt, "pacman": pacman}


@dataclass(frozen=True)
class State:
    root: Path
    settings: Settings
    stored: dict[str, str]
    current: dict[str, str]


def log(message: str) -> None:
    print(f"lim: {message}", file=sys.stderr)


def load_state(root: Path) -> State:
    settings = tamper_settings.load(root)
    stored_file = under(root, hashes.HASH_FILE)
    if not stored_file.is_file():
        raise LimError(f"{stored_file} is missing; run lim --type boot-update to write it.")
    return State(
        root,
        settings,
        hashes.read(stored_file),
        hashes.hash_boot_dir(under(root, settings.boot_dir)),
    )


def shipped_by(state: State, pending: tuple[records.Record, ...]) -> set[tuple[str, str]]:
    adapter = ADAPTERS[state.settings.package_manager]
    verify = adapter.verifier(state.root)
    found: set[tuple[str, str]] = set()
    for record in pending:
        for package in record.packages:
            if verify(package):
                found |= adapter.shipped(state.root, package, state.settings.boot_dir)
            else:
                log(f"refused {package.name} {package.version} of {record.name}.")
    return found


def check(state: State, pending: tuple[records.Record, ...]) -> verdict.Verdict:
    difference = hashes.compare(state.stored, state.current)
    shipped = shipped_by(state, pending) if pending and not difference.empty() else None
    return verdict.classify(difference, state.current, shipped)


def deliver(root: Path, kind: str, payload: dict, tolerated: tuple[str, ...]) -> None:
    try:
        watcher.send(root, kind, payload)
    except LimError as exc:
        if kind not in tolerated:
            raise
        log(f"warning: the watcher did not take the {kind} report, so it is lost: {exc}")


def report(state: State, found: verdict.Verdict, payload: dict, tolerated: tuple[str, ...]) -> None:
    for path in found.explained:
        log(f"{path} equals the file of a verified package: partial package change taken over.")
    for kind, paths in (("tamper", found.tamper), ("failed-update", found.failed_update)):
        if paths:
            log(f"{kind} report for {', '.join(paths)}.")
            deliver(state.root, kind, {**payload, "paths": list(paths)}, tolerated)


def take_over(state: State, hashes_now: dict[str, str]) -> None:
    hashes.write(under(state.root, hashes.HASH_FILE), hashes_now)


def take_over_explained(state: State, found: verdict.Verdict) -> None:
    if found.explained and not found.tamper:
        explained = {path: state.current[path] for path in found.explained}
        take_over(state, {**state.stored, **explained})


def pre(root: Path, lines: list[str]) -> records.Record:
    state = load_state(root)
    found = check(state, records.every(root))
    report(state, found, {"source": "pre-transaction"}, ("failed-update",))
    packages = ADAPTERS[state.settings.package_manager].targets(root, lines)
    record = records.create(root, packages, takes_over=not found.tamper)
    take_over_explained(state, found)
    return record


def boot(root: Path) -> None:
    state = load_state(root)
    found = check(state, records.every(root))
    try:
        transport, problem = watcher.used_transport(root), None
    except LimError as exc:
        transport, problem = {watcher.DIGEST_KEY: None}, exc
    payload = {"source": "boot", **transport}
    report(state, found, payload, ())
    take_over_explained(state, found)
    if not (found.tamper or found.failed_update):
        log("boot files match their stored hashes; confirm report.")
        watcher.send(root, "confirm", payload)
    if problem is not None:
        raise problem


def post(root: Path) -> None:
    name = records.current_name(root)
    if name is None:
        log("no pending record names this transaction; no boot file hash is taken over.")
        return
    if ADAPTERS[tamper_settings.load(root).package_manager].interrupted(root):
        log(f"the package run failed; {name} stays behind and no boot file hash is taken over.")
        return
    record = records.load(root, name)
    if record.takes_over:
        state = load_state(root)
        others = records.left_behind(root)
        if others:
            take_over(
                state,
                verdict.own_takeover(state.stored, state.current, shipped_by(state, (record,))),
            )
        else:
            take_over(state, state.current)
    else:
        log("the pre-transaction check sent a tamper report; no boot file hash is taken over.")
    records.finish(root, name)
