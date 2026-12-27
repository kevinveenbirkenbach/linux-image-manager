import os
import re
import shlex
import subprocess
from pathlib import Path

from lim.core import fsutil, ui
from lim.core.errors import LimError
from lim.storage import tables

MKINITCPIO_CONF_PATH = "etc/mkinitcpio.conf"
MKINITCPIO_DROPIN_DIR = "etc/mkinitcpio.conf.d"
MKINITCPIO_PRESET_DIR = "etc/mkinitcpio.d"
_SPACE_OR_COMMENTS = r"(?:\s|#[^\n]*\n)*"
_WORD = r"[^\s#)][^\s)]*"
_ACTIVE_HOOKS = re.compile(
    rf"^[ \t]*HOOKS=\(({_SPACE_OR_COMMENTS}(?:{_WORD}\s{_SPACE_OR_COMMENTS})*(?:{_WORD})?)\)",
    re.MULTILINE,
)
_CONTINUATION = re.compile(r"^([^#\n]*)\\\n", re.MULTILINE)
_COMMENT = re.compile(r"(?<!\S)#[^\n]*")
_PLAIN_WORD = re.compile(r"([\"']?)[^\s\"'\\$`()]+\1")
_PRESET_NAMES = re.compile(r"^[ \t]*PRESETS=\(([^)]*)\)", re.MULTILINE)
_PRESET_CONFIG = re.compile(r"^[ \t]*(\w+)_config=(.*)$", re.MULTILINE)
_HOOKS_MUTATION = re.compile(
    r"^[ \t]*((?:declare|typeset|local|readonly|export|unset)\b[^\n#]*\bHOOKS\b"
    r"|HOOKS\+=|HOOKS\[)",
    re.MULTILINE,
)

HooksMatch = tuple[Path, re.Match[str]]


def _last_active_hooks(text: str) -> re.Match[str] | None:
    hooks = list(_ACTIVE_HOOKS.finditer(text))
    return hooks[-1] if hooks else None


def hook_names(array: re.Match[str], path: Path) -> list[str]:
    try:
        return shlex.split(_CONTINUATION.sub(r"\1", array.group(1)), comments=True)
    except ValueError as exc:
        raise LimError(f"Cannot parse the active HOOKS array in {path}: {exc}") from exc


def active_hooks(hooks: str, name: str) -> list[re.Match[str]]:
    token = re.compile(rf"(?<!\S)([\"']?){re.escape(name)}\1(?=(?:\\\n)*(?:\s|\Z))")
    return [
        match
        for match in token.finditer(hooks)
        if "#" not in hooks[hooks.rfind("\n", 0, match.start()) + 1 : match.start()]
    ]


def _active_array(root: Path) -> HooksMatch:
    sources, found = effective_hooks(root)
    if found is None:
        raise LimError(f"No active HOOKS array in {', '.join(map(str, sources))}.")
    return found


def replace_hooks(root: Path, hooks: str) -> Path:
    path, array = _active_array(root)
    names = _COMMENT.sub("", _CONTINUATION.sub(r"\1", array.group(1))).split()
    behind = _COMMENT.sub("", array.string[array.end() :].partition("\n")[0]).split()
    strange = [name for name in names if not _PLAIN_WORD.fullmatch(name)] + behind
    if strange:
        raise LimError(
            f"Cannot read {strange[0]} in the HOOKS array of {path}: lim replaces only an array "
            "of plain hook names."
        )
    tables.write(path, f"{array.string[: array.start(1)]}{hooks}{array.string[array.end(1) :]}")
    return path


def insert_hook(root: Path, name: str, anchors: tuple[str, ...]) -> None:
    path, array = _active_array(root)
    if name in hook_names(array, path):
        return
    matches = [active_hooks(array.group(1), anchor) for anchor in anchors]
    if not matches[0]:
        raise LimError(f"The active HOOKS array in {path} has no {anchors[0]} hook.")
    ui.info(f"Adding the {name} hook to {path}...")
    position = array.start(1) + min(match.start() for found in matches for match in found)
    tables.write(path, f"{array.string[:position]}{name} {array.string[position:]}")


def remove_hook(root: Path, name: str) -> None:
    _, found = effective_hooks(root)
    if found is None:
        return
    path, array = found
    matches = active_hooks(array.group(1), name)
    if not matches:
        return
    ui.info(f"Removing the {name} hook from {path}...")
    text = array.string
    for match in reversed(matches):
        start, end = array.start(1) + match.start(), array.start(1) + match.end()
        text = f"{text[:start]}{text[end:].removeprefix(' ')}"
    tables.write(path, text)


def _version_sorted(directory: Path, names: list[str]) -> list[Path]:
    if not names:
        return []
    try:
        result = subprocess.run(
            ["sort", "-zV"],
            input=b"".join(os.fsencode(name) + b"\0" for name in names),
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise LimError(f"Cannot version-sort {directory} with sort -zV: {exc}") from exc
    return [directory / os.fsdecode(name) for name in result.stdout.split(b"\0") if name]


def _sorted_files(root: Path, directory: Path, pattern: str) -> list[Path]:
    fsutil.refuse_symlinks(root, directory)
    if not directory.is_dir():
        return []
    return _version_sorted(directory, [path.name for path in directory.glob(pattern)])


def _shell_words(path: Path, value: str) -> list[str]:
    try:
        words = shlex.split(value, comments=True)
    except ValueError as exc:
        raise LimError(f"Cannot parse {value.strip()!r} in {path}: {exc}") from exc
    if any("$" in word or "`" in word for word in words):
        raise LimError(f"Cannot resolve the shell expansion in {value.strip()!r} in {path}.")
    return words


def _image_config(root: Path, preset: Path, value: str) -> Path:
    words = _shell_words(preset, value)
    if len(words) != 1 or not words[0].startswith("/") or ".." in Path(words[0]).parts:
        raise LimError(f"Cannot use the config path {value.strip()!r} in {preset}.")
    if Path(words[0]).parts[1:2] == ("boot",):
        raise LimError(
            f"{preset} reads its mkinitcpio config from {words[0]} on the boot partition; "
            "lim only updates mkinitcpio configs on the root filesystem."
        )
    return root / words[0].lstrip("/")


def _preset_configs(root: Path, preset: Path) -> list[tuple[str, Path | None]]:
    fsutil.refuse_symlinks(root, preset)
    if not preset.is_file():
        return []
    text = preset.read_text()
    names = list(_PRESET_NAMES.finditer(text))
    if not names:
        return []
    configs = {match.group(1): match.group(2) for match in _PRESET_CONFIG.finditer(text)}
    builds = []
    for name in _shell_words(preset, names[-1].group(1)):
        values = [
            configs[key]
            for key in (name, "ALL")
            if key in configs and any(_shell_words(preset, configs[key]))
        ]
        config_path = _image_config(root, preset, values[0]) if values else None
        builds.append((name, config_path))
    return builds


def _last_hooks_in(root: Path, sources: list[Path]) -> HooksMatch | None:
    found = None
    for path in sources:
        fsutil.refuse_symlinks(root, path)
        if path.is_file():
            text = path.read_text(errors="surrogateescape")
            mutation = _HOOKS_MUTATION.search(text)
            if mutation is not None:
                line = text.count("\n", 0, mutation.start()) + 1
                raise LimError(
                    f"{path}:{line} changes HOOKS with {mutation.group(1)!r}, which lim does "
                    "not resolve; turn it into a plain HOOKS=(...) assignment."
                )
            array = _last_active_hooks(text)
            if array is not None:
                found = (path, array)
    return found


def _refuse_disagreement(resolved: dict[str, tuple[list[Path], HooksMatch | None]]) -> None:
    if len({None if found is None else found[0] for _, found in resolved.values()}) <= 1:
        return
    details = "; ".join(
        f"{label}: {found[0]}"
        if found
        else f"{label}: no active HOOKS in {', '.join(map(str, sources))}"
        for label, (sources, found) in resolved.items()
    )
    raise LimError(f"The mkinitcpio presets disagree on the effective HOOKS array: {details}.")


def effective_hooks(root: Path) -> tuple[list[Path], HooksMatch | None]:
    builds = [
        (f"{preset} ({name})", config_path)
        for preset in _sorted_files(root, root / MKINITCPIO_PRESET_DIR, "*.preset")
        for name, config_path in _preset_configs(root, preset)
    ]
    default_sources = [
        root / MKINITCPIO_CONF_PATH,
        *_sorted_files(root, root / MKINITCPIO_DROPIN_DIR, "*.conf"),
    ]
    if not builds:
        return default_sources, _last_hooks_in(root, default_sources)
    resolved = {}
    for label, config_path in builds:
        sources = default_sources if config_path is None else [config_path]
        resolved[label] = (sources, _last_hooks_in(root, sources))
    _refuse_disagreement(resolved)
    return next(iter(resolved.values()))
