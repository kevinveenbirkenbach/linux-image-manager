import builtins
import getpass
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pytest

from lim import cli
from lim.core import device, runner, ui
from lim.image import crossarch, wizard
from lim.image import setup as image_setup

PASSPHRASE, PASSWORD = "correct horse battery", "front door key"
KEY_LINE = "ssh-ed25519 AAAA user@host\n"
UNLOCK_ENTRIES = (
    "usr/bin/dropbear\nroot/.ssh/authorized_keys\nusr/bin/tor\netc/tor/onion/hs_ed25519_secret_key"
)
LAST = ("last_question", "last_question_but_the_passphrase")


@dataclass
class Dialogue:
    command: str
    shown: list[str]
    hidden: list[str]
    done: list[str]
    begun: list[list]

    def run(self) -> None:
        cli.main(["--type", self.command, "--auto-confirm"])


def _reply(queue: list[str], done: list[str], *prompts: str) -> str:
    prompt = "".join(prompts)
    assert not done, f"asked after the last question: {prompt}"
    assert queue, f"no scripted answer is left for: {prompt}"
    return queue.pop(0)


def _fill_root(root: Path) -> None:
    for folder in ("etc/initramfs-tools", "etc/ssh", "etc/tor/initramfs-onion", "home/pi", "boot"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    (root / "etc/mkinitcpio.conf").write_text("HOOKS=(base udev block filesystems fsck)\n")
    for image in ("initrd.img-6", "initramfs-linux.img"):
        (root / "boot" / image).write_bytes(b"initramfs")
    (root / "etc/fstab").write_text("/dev/mmcblk0p2 / ext4 defaults 0 1\n")
    (root / "etc/hostname").write_text("raspberrypi\n")
    (root / "etc/tor/initramfs-onion/hostname").write_text(f"{'a' * 56}.onion\n")


def _fill_boot(boot: Path) -> None:
    (boot / "cmdline.txt").write_text("console=tty1 root=/dev/mmcblk0p2 rootwait\n")
    (boot / "config.txt").write_text("arm_64bit=1\n")


FILLS = {"root": _fill_root, "boot": _fill_boot}


@pytest.fixture
def machine(monkeypatch, tmp_path, fake_runner, home):
    begun: list[list] = []
    run = fake_runner.run

    def mounting(cmd, **options):
        done = run(cmd, **options)
        target = Path(str(cmd[-1]))
        working = target.parent.name.startswith("linux-image-manager-")
        if cmd[0] == "mount" and working and target.name in FILLS:
            FILLS[target.name](target)
        return done

    monkeypatch.setattr(runner, "run", mounting)
    fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
    fake_runner.outputs["-s UUID"] = "aaaaaaaa-0000-4000-8000-000000000001"
    fake_runner.outputs["losetup -Pf"] = "/dev/loop9"
    fake_runner.outputs["lsinit"] = UNLOCK_ENTRIES
    fake_runner.success_by_fragment.update({" pacman ": False, "/root /usr/bin/env": True})
    (home / "id.pub").write_text(KEY_LINE)
    (tmp_path / "work").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "work"))
    monkeypatch.setattr(device, "is_block_device", lambda _path: True)
    monkeypatch.setattr(device, "SYS_CLASS_BLOCK_PATH", tmp_path / "sys")
    monkeypatch.setattr(device.Device, "optimal_blocksize", property(lambda _self: "4096"))
    monkeypatch.setattr(crossarch, "ensure_ready", lambda _architecture: None)
    monkeypatch.setattr(ui, "at_a_terminal", lambda: True)

    def prepare(plan) -> str:
        plan.image_folder = tmp_path
        return "op"

    for module in (wizard, image_setup):
        monkeypatch.setattr(module.cache, "prepare_image_folder", prepare)
        monkeypatch.setattr(module.verify, "confirm_unverified", lambda _plan: None)
        monkeypatch.setattr(module.verify, "verify_image", lambda _plan: None)
    monkeypatch.setattr(image_setup.system, "is_root", lambda: True)
    monkeypatch.setattr(cli.system, "ensure_root", lambda: None)
    return begun


def _guided(key: Path) -> tuple[list[str], list[str]]:
    shown = ["y", "raspios", "1", "sda", "sda", "pi4", "", str(key)]
    hidden = [PASSWORD, "typo", PASSWORD, PASSWORD, PASSPHRASE, "typo", PASSPHRASE, PASSPHRASE]
    return shown, hidden


def _image(key: Path) -> tuple[list[str], list[str]]:
    shown = ["sda", "sda", "linux", "arch", "4", "y", "y", "y", "ext4"]
    shown += ["n", "n", str(key), "n", "y", "my-pi", "n"]
    hidden = [PASSPHRASE, "typo", PASSPHRASE, PASSPHRASE, PASSWORD, "typo", PASSWORD, PASSWORD]
    return shown, hidden


DIALOGUES = {"guided": _guided, "image": _image}


@pytest.fixture(params=DIALOGUES)
def dialogue(request, monkeypatch, machine, home, fake_runner):
    shown, hidden = DIALOGUES[request.param](home / "id.pub")
    done: list[str] = []

    def secret(prompt: str) -> str:
        machine.append(list(fake_runner.commands()))
        return _reply(hidden, done, prompt)

    def told(tell, *words) -> None:
        done.append(tell.__name__)
        tell(*words)

    monkeypatch.setattr(builtins, "input", partial(_reply, shown, done))
    monkeypatch.setattr(getpass, "getpass", secret)
    for name in LAST:
        monkeypatch.setattr(ui, name, partial(told, getattr(ui, name)))
    return Dialogue(request.param, shown, hidden, done, machine)
