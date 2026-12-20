import base64
import json
from pathlib import Path

import pytest

from lim.core import runner
from lim.core.errors import LimError
from lim.image.security.tang.options import TangOptions

WG_TEXT = (
    "[Interface]\n"
    "PrivateKey = AAAA\n"
    "Address = 10.8.0.2/32\n"
    "\n"
    "[Peer]\n"
    "PublicKey = BBBB\n"
    "Endpoint = vpn.example.org:51820\n"
    "AllowedIPs = 10.8.0.1/32, 10.20.0.0/24  # tang and its site\n"
)
ONION = "abcdefghijklmnop.onion"
ADV = {"keys": [{"kty": "EC", "alg": "ES512", "x": "sig"}, {"kty": "EC", "alg": "ECMR", "x": "x"}]}


@pytest.fixture
def wireguard_config():
    return {
        "version": 1,
        "transport": "wireguard",
        "wireguard": {"config": WG_TEXT},
        "relay_address": "192.168.7.9",
        "window_minutes": 10,
        "grace_minutes": 5,
        "retry_seconds": 60,
    }


@pytest.fixture
def tor_config():
    return {
        "version": 1,
        "transport": "tor",
        "tor": {"onion": ONION, "client_auth_key": "descriptor:x25519:KEY"},
        "relay_address": "192.168.7.9",
        "window_minutes": 10,
        "grace_minutes": 5,
        "retry_seconds": 60,
    }


@pytest.fixture
def write_config(tmp_path):
    def write(data, mode):
        path = tmp_path / "transport.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        path.chmod(mode)
        return path

    return write


@pytest.fixture
def local_install(monkeypatch):
    calls = []

    def run(cmd, **options):
        assert options["sudo"] is True
        if cmd[:2] == ["ln", "-sfn"]:
            link = Path(cmd[3])
            link.unlink(missing_ok=True)
            link.symlink_to(cmd[2])
        elif cmd[:2] == ["install", "-d"]:
            Path(cmd[4]).mkdir(mode=int(cmd[3], 8), parents=True, exist_ok=True)
        else:
            assert cmd[:3] == ["install", "-D", "-m"]
            mode, source, target = cmd[3], Path(cmd[4]), Path(cmd[5])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
            target.chmod(int(mode, 8))
            calls.append(target)

    monkeypatch.setattr(runner, "run", run)
    return calls


def b64(data):
    return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")


def tang_jwe(url, adv):
    return f"{b64({'clevis': {'pin': 'tang', 'tang': {'url': url, 'adv': adv}}})}..iv.ct.tag"


class FakeLuks:
    def __init__(self):
        self.slots = {0: None}
        self.commands = []
        self.failing = set()
        self.listed_pin = "sss"

    def add(self, slot, urls, adv):
        self.slots[slot] = (tuple(urls), adv)

    def _token(self, slot):
        urls, adv = self.slots[slot]
        header = {
            "clevis": {"pin": "sss", "sss": {"t": 1, "jwe": [tang_jwe(u, adv) for u in urls]}}
        }
        return {"type": "clevis", "keyslots": [str(slot)], "jwe": {"protected": b64(header)}}

    def metadata(self):
        bound = [slot for slot, value in self.slots.items() if value is not None]
        return json.dumps({"tokens": {str(i): self._token(s) for i, s in enumerate(bound)}})

    def listing(self):
        lines = []
        for slot, value in self.slots.items():
            if value is not None:
                configs = {
                    "sss": {"t": 1, "pins": {"tang": [{"url": url} for url in value[0]]}},
                    "tang": {"url": value[0][0]},
                }
                config = json.dumps(configs[self.listed_pin])
                lines.append(f"{slot}: {self.listed_pin} '{config}'")
        return "\n".join(lines)

    def output(self, cmd, **_options):
        self.commands.append([str(part) for part in cmd])
        return self.metadata() if "luksDump" in cmd else self.listing()

    def run(self, cmd, **options):
        cmd = [str(part) for part in cmd]
        self.commands.append(cmd)
        action = cmd[cmd.index("luks") + 1]
        if action in self.failing:
            raise LimError(options["error_msg"])
        if action == "bind":
            config = json.loads(cmd[-1])
            pins = config["pins"]["tang"]
            self.add(
                min(set(range(32)) - set(self.slots)), [p["url"] for p in pins], pins[0]["adv"]
            )
        if action == "unbind":
            del self.slots[int(cmd[cmd.index("-s") + 1])]

    def actions(self):
        return [cmd[cmd.index("luks") + 1] for cmd in self.commands if "luks" in cmd]


@pytest.fixture
def luks(monkeypatch):
    fake = FakeLuks()
    monkeypatch.setattr(runner, "output", fake.output)
    monkeypatch.setattr(runner, "run", fake.run)
    return fake


@pytest.fixture
def bind(write_config, adv_file):
    def build(data, **overrides):
        values = {
            "url": "http://10.8.0.1:7500",
            "transport": data["transport"],
            "transport_config": write_config(data, 0o600),
            "adv": adv_file,
            "relay_url": "http://192.168.7.9:7500",
            "remove": False,
        }
        values.update(overrides)
        return TangOptions(**values)

    return build


@pytest.fixture
def adv_file(tmp_path):
    path = tmp_path / "adv.jws"
    path.write_text(json.dumps(ADV), encoding="utf-8")
    return path
