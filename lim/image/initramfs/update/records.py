import pwd
from pathlib import Path

from lim.core import system
from lim.core.errors import LimError
from lim.image.security import unlock


def _records_dir() -> Path:
    return unlock.records_dir(Path(pwd.getpwnam(system.real_user()).pw_dir))


def _saved_records() -> tuple[dict[str, dict], list[str]]:
    loaded = {path.stem: unlock.read_record(path) for path in _records_dir().glob("*.json")}
    readable = {
        name: loaded[name]
        for name in sorted(loaded)
        if loaded[name] is not None and unlock.RECORD_NAME.fullmatch(name)
    }
    return readable, sorted(name for name in loaded if name not in readable)


def _candidates(records: dict[str, dict], luks_uuid: str) -> list[str]:
    return [
        name for name, record in records.items() if record.get("luks_uuid") in (None, "", luks_uuid)
    ]


def _bound_names(records: dict[str, dict], luks_uuid: str) -> list[str]:
    return [name for name, record in records.items() if record.get("luks_uuid") == luks_uuid]


def _unclear(reason: str, candidates: list[str], new: str | None) -> LimError:
    pick = f" Candidate records: {candidates}. Pick one with --unlock-target NAME."
    own = f" If the disk has none, pass the image's own hostname: --unlock-target {new}."
    return LimError(
        f"{reason}; boot-update does not guess which unlock record belongs to this disk."
        f"{pick if candidates else ''}{'' if new is None else own}"
    )


def named(target: str, luks_uuid: str) -> tuple[str, dict]:
    records, _ = _saved_records()
    name = unlock.record_name(target)
    if name not in records:
        names = _bound_names(records, luks_uuid)
        if names:
            raise LimError(
                f"No readable unlock record is named {name}, but this disk already has the record "
                f"{' and '.join(names)}; pick it with --unlock-target."
            )
        raise _unclear(
            f"No readable unlock record is named {name}; --add-tor-unlock creates a missing one, "
            "but only under the image's own hostname",
            _candidates(records, luks_uuid),
            None,
        )
    return name, unlock.disk_record(_records_dir() / f"{name}.json", luks_uuid)


def bound(luks_uuid: str) -> str | None:
    records, _ = _saved_records()
    names = _bound_names(records, luks_uuid)
    return names[0] if len(names) == 1 else None


def possible(luks_uuid: str) -> list[str]:
    records, _ = _saved_records()
    return _candidates(records, luks_uuid)


def select(unlock_target: str | None, luks_uuid: str, hostname: str) -> tuple[str, dict]:
    records, unreadable = _saved_records()
    own = unlock.record_name(hostname)
    names = _bound_names(records, luks_uuid)
    if unlock_target is not None and (names or unlock.record_name(unlock_target) != own):
        return named(unlock_target, luks_uuid)
    if len(names) > 1:
        raise _unclear(
            f"Several unlock records belong to the disk with LUKS UUID {luks_uuid}", names, None
        )
    if names:
        return names[0], records[names[0]]
    chosen = unlock_target is not None
    return _own_record(own, records, unreadable, luks_uuid, chosen=chosen)


def _twin(saved: str | None, name: str) -> str:
    if saved in (None, name):
        return ""
    return f"; {saved} differs from {name} only in case, and ssh would trust the host keys of both"


def _own_record(
    name: str, records: dict[str, dict], unreadable: list[str], luks_uuid: str, *, chosen: bool
) -> tuple[str, dict]:
    candidates = _candidates(records, luks_uuid)
    same = unlock.saved_as(_records_dir(), name)
    twin = _twin(same, name)
    other = records.get(same, {}).get("luks_uuid")
    if other:
        raise _unclear(
            f"The unlock record {same} belongs to the disk with LUKS UUID {other}, not "
            f"{luks_uuid}{twin}; give this image its own hostname to keep both disks unlockable",
            candidates,
            None,
        )
    new = name if same is None else None
    if name in records or (new and (chosen or not (records or unreadable))):
        return name, {**records.get(name, {}), "luks_uuid": luks_uuid}
    reason = f"No unlock record is named {name} or bound to the disk with LUKS UUID {luks_uuid}"
    if twin:
        reason += f"{twin}; give this image its own hostname unless {same} is its record"
    if unreadable:
        reason += f"; repair or move away the unreadable records: {unreadable}"
    raise _unclear(reason, candidates, new)
