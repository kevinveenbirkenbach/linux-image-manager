from dataclasses import dataclass

import pytest

from lim.core import runner, system
from lim.image.initramfs.initramfs_tools import InitramfsToolsBackend
from lim.image.initramfs.update import run as boot_update
from lim.image.security.tang import flow
from lim.image.security.tang.options import TangOptions
from lim.image.session import ImageSession
from tests.unit.image.initramfs._boot_update_image import (
    build_image,
    make_options,
    writes_images,
)
from tests.unit.image.initramfs.remote._fakes import FULL_LISTING
from tests.unit.image.tang.conftest import FakeLuks

URLS = ("http://192.168.7.9:7500", "http://10.8.0.1:7500")
OLD_ADV = {"keys": [{"kty": "EC", "alg": "ES512", "x": "old"}]}


@pytest.fixture
def fake_runner(fake_runner):
    fake_runner.defaults["lsinitramfs"] = FULL_LISTING
    fake_runner.defaults["lsinitcpio"] = FULL_LISTING
    return fake_runner


@dataclass(frozen=True)
class Image:
    session: ImageSession
    backend: InitramfsToolsBackend
    luks: FakeLuks
    options: TangOptions

    def update(self) -> None:
        boot_update.update_image(make_options(), self.session, self.backend, self.options)

    def unbound(self) -> list[int]:
        return [int(cmd[cmd.index("-s") + 1]) for cmd in self.luks.commands if "unbind" in cmd]

    def at_rebuild(self, monkeypatch, look) -> list:
        seen = []
        rebuild = writes_images(self.backend, self.session, lambda _root: seen.append(look()))
        monkeypatch.setattr(self.backend, "rebuild_initramfs", rebuild)
        return seen


@pytest.fixture
def routed(monkeypatch, fake_runner, luks):
    def run(cmd, **options):
        target = luks if "luks" in [str(part) for part in cmd] else fake_runner
        return target.run(cmd, **options)

    def output(cmd, **options):
        parts = [str(part) for part in cmd]
        target = luks if "luks" in parts or "luksDump" in parts else fake_runner
        return target.output(cmd, **options)

    monkeypatch.setattr(runner, "run", run)
    monkeypatch.setattr(runner, "output", output)
    luks.add(1, URLS, OLD_ADV)
    return luks


@pytest.fixture
def image(monkeypatch, tmp_path, routed, bind, wireguard_config):
    monkeypatch.setattr(system, "real_home", lambda: tmp_path / "home")
    backend = InitramfsToolsBackend()
    monkeypatch.setattr(flow, "install_packages", lambda *_args: None)
    monkeypatch.setattr(flow.package_hooks, "install", lambda *_args: None)
    monkeypatch.setattr(backend, "install_tang_transport", lambda *_args: None)
    return Image(build_image(tmp_path, backend), backend, routed, bind(wireguard_config))
