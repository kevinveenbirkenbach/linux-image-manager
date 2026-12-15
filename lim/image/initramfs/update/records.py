import pwd
from pathlib import Path

from lim.core import system
from lim.core.errors import LimError
from lim.image.security import unlock


def _records_dir() -> Path:
    return unlock.records_dir(Path(pwd.getpwnam(system.real_user()).pw_dir))


def _saved_records() -> dict[str, dict]:
    loaded = {path.stem: unlock.read_record(path) for path in _records_dir().glob("*.json")}
    return {name: loaded[name] for name in sorted(loaded) if loaded[name] is not None}


def _unclear(reason: str, candidates: list[str]) -> LimError:
    return LimError(
        f"{reason}; boot-update does not guess which unlock record belongs to this disk. "
        f"Candidate records: {candidates}. Pick one with --unlock-target NAME."
    )


def _named_record(
    target: str, records: dict[str, dict], candidates: list[str], luks_uuid: str
) -> tuple[str, dict]:
    name = unlock.record_name(target)
    if name not in records:
        raise _unclear(f"No unlock record is named {name}", candidates)
    return name, unlock.disk_record(_records_dir() / f"{name}.json", luks_uuid)


def _bound_record(records: dict[str, dict], luks_uuid: str) -> tuple[str, dict] | None:
    bound = [name for name, record in records.items() if record.get("luks_uuid") == luks_uuid]
    if len(bound) > 1:
        raise _unclear(
            f"Several unlock records belong to the disk with LUKS UUID {luks_uuid}", bound
        )
    if bound:
        return bound[0], records[bound[0]]
    return None


def select(
    unlock_target: str | None, luks_uuid: str, hostname: str, *, makes_target: bool
) -> tuple[str, dict]:
    records = _saved_records()
    candidates = [
        name for name, record in records.items() if record.get("luks_uuid") in (None, "", luks_uuid)
    ]
    if unlock_target is not None:
        return _named_record(unlock_target, records, candidates, luks_uuid)
    bound = _bound_record(records, luks_uuid)
    if bound is not None:
        return bound
    name = unlock.record_name(hostname)
    other = records.get(name, {}).get("luks_uuid")
    if other:
        raise _unclear(
            f"The unlock record {name} belongs to the disk with LUKS UUID {other}, not "
            f"{luks_uuid}; give this image its own hostname to keep both disks unlockable",
            candidates,
        )
    if name in records or makes_target or not candidates:
        return name, {**records.get(name, {}), "luks_uuid": luks_uuid}
    raise _unclear(
        f"No unlock record is named {name} or bound to the disk with LUKS UUID {luks_uuid}",
        candidates,
    )
