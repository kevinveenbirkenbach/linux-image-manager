import shlex
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.image.security.tamper import records, transaction, verdict
from lim.image.security.tamper import settings as tamper_settings
from lim.image.security.tamper.settings import under
from lim.image.security.tang import hashes
from lim.storage import tables

RECORD_KEY = "accepted_boot_files"


class TamperedBootError(LimError):
    def __init__(self, message: str, paths: list[str]) -> None:
        super().__init__(message)
        self.paths = paths


@dataclass(frozen=True)
class Left:
    path: str
    digest: str | None
    written: int | None


@dataclass(frozen=True)
class Refresh:
    pending: tuple[records.Record, ...]
    accepted: tuple[dict, ...]
    failed_update: tuple[Left, ...]


NO_CHECK = Refresh((), (), ())


def _hash_file(root: Path) -> Path:
    return under(root, hashes.HASH_FILE)


def _refuse_linked_store(root: Path) -> None:
    for path in (_hash_file(root), records.pending_dir(root)):
        fsutil.refuse_symlinks(root, path)


def write_store(root: Path, found: dict[str, str]) -> None:
    _refuse_linked_store(root)
    hashes.write(_hash_file(root), found)


def _relative(path: Path, boot_dir: Path, known: set[str]) -> str:
    if not path.is_absolute() or ".." in path.parts or not path.is_relative_to(boot_dir):
        raise LimError(f"--accept-boot-file {path} lies outside the boot partition {boot_dir}.")
    relative = path.relative_to(boot_dir).as_posix()
    fitting = known & {hashes.escaped(relative), relative}
    if len(fitting) > 1:
        raise LimError(
            f"--accept-boot-file {path} fits two boot files. For the one with exactly this name "
            f"write {shlex.quote(str(boot_dir / hashes.escaped(relative)))}; for the one that is "
            f"only listed as {relative} write the invisible character itself."
        )
    if not fitting:
        raise LimError(f"--accept-boot-file {path} names no file of the boot partition {boot_dir}.")
    return fitting.pop()


def _accepted(state: transaction.State, boot_files: tuple[Path, ...]) -> tuple[dict, ...]:
    known = state.stored.keys() | state.current.keys()
    relatives = sorted({_relative(path, state.settings.boot_dir, known) for path in boot_files})
    return tuple(
        {"path": relative, "old": state.stored.get(relative), "new": state.current.get(relative)}
        for relative in relatives
    )


def _shown(digest: str | None) -> str:
    return "absent" if digest is None else digest


def _log(found: verdict.Verdict, accepted: tuple[dict, ...]) -> None:
    for entry in accepted:
        old, new = _shown(entry["old"]), _shown(entry["new"])
        ui.info(f"Accepted {entry['path']}: sha256 {old} -> {new}")
    for path in found.explained:
        ui.info(f"{path} equals the file of a verified package: partial package change.")
    for path in found.failed_update:
        ui.info(f"{path} was left by a failed package transaction; this refresh rebuilds it.")


def _is_leftover(state: transaction.State, path: str) -> bool:
    name = Path(path).name
    return (
        path not in state.stored
        and "\\" not in path
        and state.current.get(path) != hashes.NOT_HASHED
        and name.startswith(tables.TEMP_PREFIX)
        and len(name) > len(tables.TEMP_PREFIX)
    )


def _leftover_advice(state: transaction.State, tamper: list[str]) -> str:
    leftovers = [
        shlex.quote(str(state.settings.boot_dir / path))
        for path in tamper
        if _is_leftover(state, path)
    ]
    if not leftovers:
        return ""
    pronoun = "it" if len(leftovers) == 1 else "them"
    return (
        f" If a killed lim run left {', '.join(leftovers)} behind, delete {pronoun} on the boot "
        f"partition of the disk that is updated and run boot-update again instead of accepting "
        f"{pronoun}."
    )


def check(root: Path, boot_mount: Path, boot_files: tuple[Path, ...]) -> Refresh:
    _refuse_linked_store(root)
    if not _hash_file(root).is_file():
        if boot_files:
            raise LimError(
                f"--accept-boot-file needs stored boot file hashes, but {_hash_file(root)} is "
                "missing."
            )
        return NO_CHECK
    state = transaction.State(
        root,
        tamper_settings.load(root),
        hashes.read(_hash_file(root)),
        hashes.hash_boot_dir(boot_mount),
    )
    pending = records.every(root)
    found = transaction.check(state, pending)
    accepted = _accepted(state, boot_files)
    hashes.refuse_unhashed({entry["path"]: entry["new"] for entry in accepted})
    names = {entry["path"] for entry in accepted}
    tamper = [path for path in found.tamper if path not in names]
    if tamper:
        advice = _leftover_advice(state, tamper)
        raise TamperedBootError(
            f"Tamper report: the boot files {', '.join(tamper)} differ from "
            f"{_hash_file(root)}; the refresh stops before any write and takes over no hash. "
            f"Name a hand edit with --accept-boot-file PATH in an offline boot-update.{advice}",
            tamper,
        )
    _log(found, accepted)
    left = tuple(
        Left(path, state.current.get(path), fsutil.written_at(boot_mount / path))
        for path in found.failed_update
        if path not in names
    )
    return Refresh(pending, accepted, left)


def refuse_unrecorded(
    boot_files: tuple[Path, ...], selected: tuple[str, dict] | None, *, tor: bool
) -> None:
    if selected is None or tor or not boot_files:
        return
    if selected[1].get("target"):
        return
    raise LimError(
        f"--accept-boot-file records the accepted files in the unlock record {selected[0]}, "
        "but no unlock target is known for it; pick a record with a target through "
        "--unlock-target NAME."
    )


def note(selected: tuple[str, dict] | None, refresh: Refresh) -> tuple[str, dict] | None:
    if selected is None or not refresh.accepted:
        return selected
    name, record = selected
    return name, {**record, RECORD_KEY: list(refresh.accepted)}


def watched(root: Path) -> bool:
    return under(root, tamper_settings.SETTINGS_FILE).is_file()


def refuse_stale(root: Path, boot_mount: Path, refresh: Refresh) -> None:
    if not refresh.failed_update or not watched(root):
        return
    now = hashes.hash_boot_dir(boot_mount)
    stale = [
        left.path
        for left in refresh.failed_update
        if left.digest is not None
        and now.get(left.path) == left.digest
        and fsutil.written_at(boot_mount / left.path) == left.written
    ]
    if stale:
        raise LimError(
            f"The boot files {', '.join(stale)} were left by a failed package "
            "transaction and the initramfs rebuild did not rewrite them; no hash is taken over. "
            "Remove them or name them with --accept-boot-file PATH in an offline boot-update."
        )


def _store(root: Path, updates: dict[str, str | None]) -> None:
    merged = {**hashes.read(_hash_file(root)), **updates}
    write_store(root, {path: digest for path, digest in merged.items() if digest is not None})


def accept(root: Path, refresh: Refresh) -> None:
    if not refresh.accepted or not watched(root):
        return
    _store(root, {entry["path"]: entry["new"] for entry in refresh.accepted})
    ui.info(f"Wrote the accepted boot file hashes to {_hash_file(root)}.")


def _own_edits(before: dict[str, str], after: dict[str, str], stored: dict[str, str]) -> list[str]:
    return sorted(
        path
        for path in before.keys() | after.keys()
        if before.get(path) != after.get(path) and stored.get(path) == before.get(path)
    )


def own_edit(root: Path, boot_mount: Path, edit: Callable[[], None]) -> None:
    if not (watched(root) and _hash_file(root).is_file()):
        edit()
        return
    before = hashes.hash_boot_dir(boot_mount)
    edit()
    after = hashes.hash_boot_dir(boot_mount)
    edited = _own_edits(before, after, hashes.read(_hash_file(root)))
    if not edited:
        return
    _store(root, {path: after.get(path) for path in edited})
    ui.info(f"Accepted lim's own edit of {', '.join(edited)} in {_hash_file(root)}.")


def take_over(root: Path, boot_mount: Path, refresh: Refresh) -> None:
    if not watched(root):
        return
    write_store(root, hashes.hash_boot_dir(boot_mount))
    current = records.current_name(root)
    for record in refresh.pending:
        if record.name == current:
            records.finish(root, record.name)
        else:
            records.delete(root, record.name)
    ui.info(f"Took over the boot file hashes in {_hash_file(root)}.")
