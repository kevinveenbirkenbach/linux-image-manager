from pathlib import Path, PurePosixPath

import pytest

from lim.image.security import unlock
from tests.e2e import _ssh_harness
from tests.e2e.fixtures import remote_operator
from tests.integration import _container

REPO_ROOT = Path(__file__).resolve().parents[2]
NAME = "lim-it"
LOGIN = "lim-it"
ADDRESS = "127.0.0.1"
INITRD = "/boot/initrd.img-6.1.0-lim-it"
DROPBEAR_KEYS = "/etc/dropbear/initramfs/authorized_keys"
BACKUP_PARENT = "/var/backups/lim/boot"
KEYS_ENTRY = "root-lim/.ssh/authorized_keys"
ROOT_ENTRY = "-rw-r--r--   1 root     root           66 Jan  1  1970 cryptroot/crypttab"
LISTING_WITHOUT_DROPBEAR = f"{KEYS_ENTRY}\n{ROOT_ENTRY}\n"
FULL_LISTING = f"usr/sbin/dropbear\n{LISTING_WITHOUT_DROPBEAR}"

pytestmark = [
    pytest.mark.e2e_docker,
    pytest.mark.skipif(
        None in (_container.DOCKER, _ssh_harness.SSH, _ssh_harness.SSH_KEYGEN),
        reason="needs docker, ssh and ssh-keygen",
    ),
]


@pytest.fixture(scope="module")
def target(tmp_path_factory):
    state = tmp_path_factory.mktemp("lim-it-target")
    host_public_key = _ssh_harness.keygen(state / "host_key", "ed25519")
    _ssh_harness.keygen(state / "client_key", "ed25519")
    _ssh_harness.keygen(state / "old_key", "ed25519")
    (state / "listing").write_text(FULL_LISTING)
    name = _container.start(REPO_ROOT, state, LOGIN, INITRD)
    try:
        port = _container.published_port(name)
        _container.await_ready(name, port)
        yield _container.SshTarget(name, port, state, host_public_key)
    finally:
        _container.remove(name)


def _options(target):
    return ["-p", str(target.port), *remote_operator.login_options(target.state / "client_key")]


def _pin(operator, public_key, image_root):
    (image_root / "etc/ssh").mkdir(parents=True, exist_ok=True)
    (image_root / "etc/ssh/ssh_host_ed25519_key.pub").write_text(public_key + "\n")
    remote_operator.pin_system(operator, NAME, image_root)


@pytest.fixture
def operator(tmp_path, monkeypatch, target):
    op = remote_operator.operator(tmp_path / "home", monkeypatch)
    _pin(op, target.host_public_key, tmp_path / "image")
    record = {
        "target": ADDRESS,
        "key": "",
        "unlock_command": "cryptroot-unlock",
        "luks_uuid": "uuid-lim-it",
        "hostname": NAME,
    }
    remote_operator.save_record(op, NAME, record)
    remote_operator.route_ssh(monkeypatch, _options(target))
    return op


def _connection(operator):
    return remote_operator.connection(operator, NAME, ADDRESS, LOGIN)


def _on_target(operator, target, command):
    return remote_operator.target_output(_connection(operator), _options(target), command)


def _temp_dirs(operator, target):
    temp_root = PurePosixPath(_on_target(operator, target, ["mktemp", "-d", "-u"]).strip()).parent
    found = _on_target(
        operator,
        target,
        ["find", str(temp_root), "-mindepth", "1", "-maxdepth", "1", "-name", "tmp.*"],
    )
    return set(found.split())


def _update_flags(tmp_path):
    _ssh_harness.keygen(tmp_path / "new_key", "ed25519")
    return ["--authorized-key", str(tmp_path / "new_key.pub"), "--replace-authorized-keys"]


def test_remote_update_writes_the_keys_records_them_and_cleans_up(
    tmp_path, operator, target, monkeypatch
):
    target.serve_listing(FULL_LISTING)
    temp_before = _temp_dirs(operator, target)
    flags = _update_flags(tmp_path)
    prompts = remote_operator.script_prompts(monkeypatch, "n")
    code = remote_operator.run_lim(remote_operator.remote_argv(_connection(operator), flags))
    assert code == 0
    new_key = (tmp_path / "new_key.pub").read_text().strip()
    assert _on_target(operator, target, ["sudo", "cat", DROPBEAR_KEYS]).strip() == new_key
    assert _temp_dirs(operator, target) == temp_before
    backup_modes = _on_target(
        operator,
        target,
        ["sudo", "find", BACKUP_PARENT, "-mindepth", "1", "-maxdepth", "1", "-printf", r"%m\n"],
    ).split()
    assert backup_modes
    assert set(backup_modes) == {"700"}
    record = unlock.read_record(unlock.records_dir(operator.home) / f"{NAME}.json")
    assert record["key"] == str(tmp_path / "new_key")
    assert any("Reboot" in prompt for prompt in prompts)


def test_listing_without_dropbear_restores_the_target(
    tmp_path, operator, target, monkeypatch, capfd
):
    keys_before = _on_target(operator, target, ["sudo", "cat", DROPBEAR_KEYS])
    initrd_before = _on_target(operator, target, ["sudo", "cat", INITRD])
    temp_before = _temp_dirs(operator, target)
    flags = _update_flags(tmp_path)
    prompts = remote_operator.script_prompts(monkeypatch, "y")
    target.serve_listing(LISTING_WITHOUT_DROPBEAR)
    try:
        code = remote_operator.run_lim(remote_operator.remote_argv(_connection(operator), flags))
    finally:
        target.serve_listing(FULL_LISTING)
    captured = capfd.readouterr()
    assert code == 1
    assert "lacks dropbear" in captured.out + captured.err
    assert "restored" in captured.out + captured.err
    assert prompts == []
    assert _on_target(operator, target, ["sudo", "cat", DROPBEAR_KEYS]) == keys_before
    assert _on_target(operator, target, ["sudo", "cat", INITRD]) == initrd_before
    assert _temp_dirs(operator, target) == temp_before


def test_host_key_mismatch_stops_before_any_upload(tmp_path, operator, target, capfd):
    temp_before = _temp_dirs(operator, target)
    impostor_key = _ssh_harness.keygen(tmp_path / "impostor_key", "ed25519")
    _pin(operator, impostor_key, tmp_path / "impostor")
    code = remote_operator.run_lim(remote_operator.remote_argv(_connection(operator), []))
    captured = capfd.readouterr()
    assert code == 1
    assert "host key does not match" in captured.out + captured.err
    _pin(operator, target.host_public_key, tmp_path / "image")
    assert _temp_dirs(operator, target) == temp_before
