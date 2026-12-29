import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from lim.core import runner
from lim.image.security.tang import binding
from tests.e2e._ssh_harness import free_port
from tests.e2e.qemu.tang import _server
from tests.e2e.storage import _blockdev
from tests.e2e.storage._blockdev import THROWAWAY_LUKS_PHRASE

TOOLS = ("clevis", "clevis-luks-bind", "clevis-luks-unlock", "clevis-luks-unbind", "jose")
HOST = "127.0.0.1"
ROOT = Path("/")
MAPPER = "lim-e2e-key-host"

pytestmark = [
    *_blockdev.ROOT_STORAGE,
    pytest.mark.skipif(
        any(shutil.which(tool) is None for tool in TOOLS) or not _server.TANGD.is_file(),
        reason=f"needs {', '.join(TOOLS)} and {_server.TANGD}",
    ),
]


@dataclass(frozen=True)
class Bound:
    path: str
    key_host: _server.TangFront

    def the_key_host_opens_it(self) -> bool:
        argv = ["clevis", "luks", "unlock", "-d", self.path, "-n", MAPPER]
        opened = _blockdev.attempt(argv).returncode == 0
        if opened:
            _blockdev.run(["cryptsetup", "close", MAPPER], stdin_text=None)
        return opened


@pytest.fixture
def bound(single, tmp_path, monkeypatch):
    real = runner.run

    def type_the_passphrase(cmd, **options):
        typed = {"input_text": f"{THROWAWAY_LUKS_PHRASE}\n"} if "bind" in cmd else {}
        return real(cmd, **{**options, **typed})

    monkeypatch.setattr(runner, "run", type_the_passphrase)
    database, adv = tmp_path / "tang-db", tmp_path / "tang-adv.json"
    _server.create_database(database)
    backend = _server.tangd_backend(database)
    _server.export_advertisement(backend, adv)
    front = _server.TangFront(backend, "serve")
    relay, direct = free_port(), free_port()
    urls = [f"http://{HOST}:{port}" for port in (relay, direct)]
    wanted = binding.BindRequest(json.loads(adv.read_text()), *urls)
    path = single("drive").partition_path
    with _server.listen_tcp(front, HOST, relay), _server.listen_tcp(front, HOST, direct):
        binding.add(ROOT, path, wanted, [])
        yield Bound(path, front)


def test_the_passphrase_opens_the_disk_and_the_old_key_host_never_again(bound):
    assert bound.the_key_host_opens_it()
    bound.key_host.switch("drop")
    assert not bound.the_key_host_opens_it()
    assert _blockdev.opens(bound.path, THROWAWAY_LUKS_PHRASE)

    binding.removal(ROOT, bound.path).commit()

    bound.key_host.switch("serve")
    assert not bound.the_key_host_opens_it()
    assert _blockdev.opens(bound.path, THROWAWAY_LUKS_PHRASE)


def test_a_disk_without_its_passphrase_opens_only_while_the_key_host_answers(bound):
    forget = ["cryptsetup", "luksRemoveKey", "--batch-mode", bound.path]
    _blockdev.run(forget, stdin_text=f"{THROWAWAY_LUKS_PHRASE}\n")

    assert not _blockdev.opens(bound.path, THROWAWAY_LUKS_PHRASE)
    assert bound.the_key_host_opens_it()

    bound.key_host.switch("drop")
    assert not bound.the_key_host_opens_it()
