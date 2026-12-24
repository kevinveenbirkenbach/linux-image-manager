import argparse
from dataclasses import dataclass

import yaml

from lim import catalog, config
from lim.core.errors import LimError

PROFILES_DIRECTORY = config.PACKAGE_ROOT / "data" / "profiles"
REQUIRED_FIELDS = ("architecture", "partition_layout", "command", "answers")
IMAGE_FIELDS = ("distribution", "catalog")
IMAGE_COMMANDS = ("guided", "image")
KNOWN_COMMANDS = (*IMAGE_COMMANDS, "single", "raid1")
CATALOG_TABLES = {
    "arch_rpi_images": ("arch", catalog.arch_rpi_images),
    "raspios_images": ("raspios", catalog.raspios_images),
    "manjaro_gnome_releases": ("manjaro", catalog.manjaro_gnome_releases),
}


@dataclass(frozen=True)
class ImageSource:
    distribution: str
    table: str
    key: str


@dataclass(frozen=True)
class Profile:
    name: str
    architecture: str
    partition_layout: str
    command: str
    answers: dict[str, str]
    source: ImageSource | None


def names() -> list[str]:
    return sorted(path.stem for path in PROFILES_DIRECTORY.glob("*.yml"))


def add_arguments(parser: argparse.ArgumentParser) -> None:
    guided = parser.add_argument_group("guided options (--type guided)")
    guided.add_argument(
        "--profile",
        choices=names(),
        help="Take the image choices from this hardware profile; its command must be guided "
        "(see --type profiles).",
    )


def load(name: str) -> Profile:
    known = names()
    if name not in known:
        raise LimError(f"Unknown profile {name!r}; known profiles: {', '.join(known)}.")
    with (PROFILES_DIRECTORY / f"{name}.yml").open() as handle:
        return parse(name, yaml.safe_load(handle))


def describe(profile: Profile) -> list[str]:
    source = profile.source
    image = "none" if source is None else f"{source.distribution} {source.table} {source.key}"
    answers = ", ".join(f"{key}={value}" for key, value in profile.answers.items())
    return [
        profile.name,
        f"  command: {profile.command}",
        f"  architecture: {profile.architecture}",
        f"  image: {image}",
        f"  layout: {profile.partition_layout}",
        f"  answers: {answers}",
    ]


def print_profiles() -> None:
    for name in names():
        print("\n".join(describe(load(name))))


def _check_fields(name: str, data: object) -> dict:
    if not isinstance(data, dict):
        raise LimError(f"Profile {name} is not a mapping.")
    missing = [field for field in REQUIRED_FIELDS if field not in data]
    unknown = sorted(set(data) - {*REQUIRED_FIELDS, *IMAGE_FIELDS})
    if missing or unknown:
        raise LimError(f"Profile {name}: missing fields {missing}, unknown fields {unknown}.")
    return data


def _image_source(name: str, data: dict) -> ImageSource:
    missing = [field for field in IMAGE_FIELDS if field not in data]
    if missing:
        raise LimError(f"Profile {name} writes an image but lacks {missing}.")
    table, key = data["catalog"]["table"], str(data["catalog"]["key"])
    if table not in CATALOG_TABLES:
        raise LimError(f"Profile {name}: unknown catalog table {table!r}.")
    distribution, entries = CATALOG_TABLES[table]
    if data["distribution"] != distribution:
        raise LimError(f"Profile {name}: catalog table {table} belongs to {distribution}.")
    if key not in entries():
        raise LimError(f"Profile {name}: {table} has no key {key!r}.")
    return ImageSource(distribution, table, key)


def parse(name: str, data: object) -> Profile:
    fields = _check_fields(name, data)
    command = fields["command"]
    if command not in KNOWN_COMMANDS:
        raise LimError(f"Profile {name}: unknown lim command {command!r}.")
    answers = fields["answers"]
    if not isinstance(answers, dict) or not answers:
        raise LimError(f"Profile {name}: answers must be a non-empty mapping.")
    source = _image_source(name, fields) if command in IMAGE_COMMANDS else None
    return Profile(
        name,
        str(fields["architecture"]),
        str(fields["partition_layout"]),
        command,
        {str(key): str(value) for key, value in answers.items()},
        source,
    )
