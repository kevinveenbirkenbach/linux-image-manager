import pytest

from lim.image.initramfs.update import running
from tests.unit.image.initramfs._boot_update_image import make_options
from tests.unit.image.initramfs.remote._fakes import running_root


@pytest.mark.parametrize("doubled", [True, False])
def test_two_keyslots_for_one_tang_server_are_no_current_state(
    tmp_path, fake_runner, monkeypatch, doubled
):
    _backend, root = running_root(tmp_path)
    fake_runner.outputs[f"SOURCE {root}"] = "/dev/mapper/root"
    fake_runner.outputs["-nrpso NAME,TYPE /dev/mapper/root"] = (
        "/dev/mapper/root crypt\n/dev/sda2 part\n/dev/sda disk"
    )
    slots = {"/dev/sda2": doubled}
    monkeypatch.setattr(running.binding, "report_duplicates", slots.__getitem__)
    assert running.check_running_system(make_options(), root) is not doubled


def test_an_open_image_hides_no_doubled_keyslot(tmp_path, fake_runner, monkeypatch, capsys):
    _backend, root = running_root(tmp_path)
    (root / "boot/initrd.img-6.6-v8").chmod(0o644)
    fake_runner.outputs[f"SOURCE {root}"] = "/dev/mapper/root"
    fake_runner.outputs["-nrpso NAME,TYPE /dev/mapper/root"] = (
        "/dev/mapper/root crypt\n/dev/sda2 part\n/dev/sda disk"
    )
    asked = []

    def doubled(device):
        asked.append(device)
        return True

    monkeypatch.setattr(running.binding, "report_duplicates", doubled)
    assert running.check_running_system(make_options(), root) is False
    assert asked == ["/dev/sda2"]
    assert "changed  /boot/initrd.img-6.6-v8" in capsys.readouterr().out


@pytest.mark.parametrize("tree", ["", "/dev/sda2 part\n/dev/sda disk"])
def test_a_root_without_encryption_has_no_keyslots_to_look_at(tmp_path, fake_runner, tree):
    _backend, root = running_root(tmp_path)
    fake_runner.outputs[f"SOURCE {root}"] = "/dev/sda2"
    fake_runner.outputs["-nrpso NAME,TYPE /dev/sda2"] = tree
    assert running.check_running_system(make_options(), root) is True
    assert fake_runner.find("luksDump") == []
