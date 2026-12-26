import argparse
import contextlib
import hashlib
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import yaml

from lim import config
from lim.core.errors import LimError

CATALOG_PATH = config.CATALOG_PATH
PINS_PATH = config.PINS_PATH
GITHUB_RELEASE_URL = "https://github.com/{repository}/releases/download/{tag}/"
RELEASE_REPOSITORIES = {
    "manjaro_arm_rpi4": "manjaro-arm/rpi4-images",
    "moode": "moode-player/moode",
    "retropie": "RetroPie/RetroPie-Setup",
}
RETROFLAG_REPOSITORY = "RetroFlag/retroflag-picase"
RETROFLAG_URL = (
    "https://raw.githubusercontent.com/" + RETROFLAG_REPOSITORY + "/{commit}/SafeShutdown_gpi.py"
)
_SOURCE = {"catalog": yaml.safe_load(CATALOG_PATH.read_bytes())}


def add_arguments(parser: argparse.ArgumentParser) -> None:
    images = parser.add_argument_group("image options (--type guided, image)")
    images.add_argument(
        "--catalog",
        type=Path,
        metavar="FILE",
        help="Image catalog to use instead of the bundled lim/distributions.yml "
        "(same schema; may also set arch_download_url and keyserver). "
        "Requires --catalog-sha256.",
    )
    images.add_argument(
        "--catalog-sha256",
        metavar="DIGEST",
        help="sha256 hex digest the --catalog file must match; lim refuses the file otherwise.",
    )


@contextlib.contextmanager
def refuse_gaps() -> Iterator[None]:
    try:
        yield
    except KeyError as missing:
        raise LimError(f"The image catalog lacks {missing}, or lim does not know it.") from missing


def _load() -> dict:
    return _SOURCE["catalog"]


def _table(name: str) -> dict:
    table = _load().get(name)
    if not isinstance(table, dict):
        raise LimError(f"The image catalog has no table {name}.")
    return table


def use_catalog(path: Path, sha256: str) -> None:
    if not path.is_file():
        raise LimError(f"Catalog {path} does not exist.")
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if digest != sha256.lower():
        raise LimError(f"Catalog {path} has sha256 {digest}, not the pinned {sha256}.")
    try:
        catalog = yaml.safe_load(content)
    except yaml.YAMLError as error:
        raise LimError(f"Catalog {path} cannot be parsed as YAML.") from error
    if not isinstance(catalog, dict):
        raise LimError(f"Catalog {path} is not a YAML mapping.")
    _SOURCE["catalog"] = catalog


def use_pinned_catalog(path: Path | None, sha256: str | None) -> None:
    if path is None:
        if sha256 is not None:
            raise LimError("--catalog-sha256 needs --catalog with the catalog file it pins.")
        return
    if sha256 is None:
        raise LimError("--catalog needs --catalog-sha256 with the file's sha256 digest.")
    use_catalog(path.resolve(), sha256)


def override(key: str, bundled: str) -> str:
    return _load().get(key, bundled)  # nocheck: clean.default-value -- optional catalog override


@cache
def pins() -> dict:
    with PINS_PATH.open() as handle:
        return yaml.safe_load(handle)


def release_image(source: str, key: str) -> dict[str, str]:
    pin = pins()[source]
    image = pin["images"][key]
    return {
        "url": GITHUB_RELEASE_URL.format(repository=RELEASE_REPOSITORIES[source], tag=pin["tag"]),
        "image": image["image"],
        "checksum": image["sha256"],
    }


def arch_rpi_images() -> dict[str, dict[str, str]]:
    floors = pins()["alarm_signature_not_before"]
    return {
        version: {**entry, "signature_not_before": floors[entry["architecture"]]}
        for version, entry in _table("arch_rpi_images").items()
    }


def manjaro_gnome_releases() -> dict[str, dict[str, str]]:
    releases = dict(_table("manjaro_gnome_releases"))
    releases["raspberrypi"] = {
        **releases["raspberrypi"],
        **release_image("manjaro_arm_rpi4", "gnome"),
    }
    return releases


def retropie_images() -> dict[str, dict[str, str]]:
    return {
        version: {
            **release_image("retropie", entry["variant"]),
            "architecture": entry["architecture"],
            "luks_memory_cost": entry.get("luks_memory_cost"),
        }
        for version, entry in _table("retropie_images").items()
    }


def retroflag_script() -> dict[str, str]:
    retroflag = pins()["retroflag"]
    return {
        "url": RETROFLAG_URL.format(commit=retroflag["commit"]),
        "sha256": retroflag["sha256"],
    }


def raspios_images() -> dict[str, dict[str, str]]:
    return _table("raspios_images")


def mkinitcpio_modules_by_rpi() -> dict[str, str]:
    return _table("mkinitcpio_modules_by_rpi")
