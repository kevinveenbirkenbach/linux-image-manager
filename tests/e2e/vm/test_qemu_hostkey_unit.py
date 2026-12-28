from pathlib import Path

from tests.e2e.qemu import _config, _harness
from tests.e2e.vm.test_qemu_harness_unit import _spec


def test_ssh_argv_checks_the_pinned_host_key_strictly():
    argv = _config.ssh_argv(_spec())
    assert f"HostKeyAlias={_config.HOST_KEY_ALIAS}" in argv
    assert "UserKnownHostsFile=/work/known_hosts" in argv
    assert "StrictHostKeyChecking=yes" in argv
    assert not any("/dev/null" in part for part in argv)


def test_pins_the_built_rootfs_keys_with_lim_backend(tmp_path):
    ssh_dir = tmp_path / "rootfs/etc/ssh"
    ssh_dir.mkdir(parents=True)
    (ssh_dir / "ssh_host_ecdsa_key.pub").write_text("ecdsa-sha2-nistp256 AAAA root@x\n")
    _harness._pin_host_keys(_harness.HarnessConfig(repo_root=Path("/repo"), work_dir=tmp_path))
    pinned = (tmp_path / "known_hosts").read_text()
    assert pinned == f"{_config.HOST_KEY_ALIAS} ecdsa-sha2-nistp256 AAAA\n"
