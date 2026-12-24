import errno
import os
import re

import pytest

from lim.core import device, write_plan
from lim.core.device import Device, PluggedDisk
from lim.core.errors import LimError


def test_only_a_name_that_ends_in_a_digit_gets_a_p_before_the_partition():
    assert Device("sda").partition(1) == "/dev/sda1"
    assert Device("mmcblk0").partition(1) == "/dev/mmcblk0p1"
    assert Device("nvme0n1").partition(2) == "/dev/nvme0n1p2"


class TestOptimalBlocksize:
    def test_uses_64_times_physical_block_size(self, tmp_path):
        queue = tmp_path / "sda" / "queue"
        queue.mkdir(parents=True)
        (queue / "physical_block_size").write_text("512\n")
        assert device.optimal_blocksize("sda", tmp_path) == str(64 * 512)

    def test_falls_back_to_4k_when_missing_or_garbage(self, tmp_path):
        assert device.optimal_blocksize("sda", tmp_path) == "4096"
        queue = tmp_path / "sda" / "queue"
        queue.mkdir(parents=True)
        (queue / "physical_block_size").write_text("not-a-number")
        assert device.optimal_blocksize("sda", tmp_path) == "4096"


class TestOverwriteDevice:
    @pytest.fixture
    def overwrite(self, monkeypatch, fake_runner, answers):
        monkeypatch.setattr(Device, "optimal_blocksize", property(lambda _self: "4096"))
        fake_runner.outputs["blockdev --getsize64 /dev/sda"] = str(100 * 4096)

        def answered(*typed: str) -> list[list[str]]:
            answers(*typed)
            disk = PluggedDisk("sda", "plugged")
            device.overwrite_device(disk, device.ask_zeros(disk))
            return fake_runner.find("dd", "if=/dev/zero", "of=/dev/sda", "iflag=count_bytes")

        return answered

    @pytest.mark.parametrize(
        ("answer", "written"),
        [("y", 100), ("YES", 100), ("34", 34), ("100", 100), ("999", 100), ("1", 1)],
    )
    def test_the_answer_says_how_much_is_overwritten(self, overwrite, answer, written):
        [zeros] = overwrite(answer)
        assert f"count={written * 4096}" in zeros
        assert device.unfinished() == {"/dev/sda": device.ERASED}

    @pytest.mark.parametrize("answer", ["", "N", "n", "no", "No", "0"])
    def test_nothing_is_overwritten(self, overwrite, answer):
        assert overwrite(answer) == []
        assert device.unfinished() == {}

    @pytest.mark.parametrize("answer", ["n", "y"])
    def test_a_disk_swapped_during_the_questions_is_refused(self, overwrite, fake_runner, answer):
        fake_runner.swapped.add("/dev/sda")
        with pytest.raises(LimError):
            overwrite(answer)
        assert fake_runner.find("dd") == []

    @pytest.mark.parametrize("unclear", ["nonsense", "-1", "1.5", "ja", "all", "²", "9" * 5000])
    def test_an_unclear_answer_is_asked_again(self, overwrite, unclear):
        assert overwrite(unclear, "n") == []
        assert len(overwrite(unclear, "y")) == 1


class TestSelectDevice:
    def test_valid_device(self, fake_runner, answers, monkeypatch):
        answers("sda")
        monkeypatch.setattr(device, "is_block_device", lambda path: path == "/dev/sda")
        assert device.select_device() == Device("sda")
        assert [cmd for cmd in fake_runner.commands() if "-d" in cmd] == []


SDA_PARTITION = "/dev/sda2 part\n/dev/sda disk"
NVME_ROOT = {"/dev/nvme0n1p2": "/dev/nvme0n1p2 part\n/dev/nvme0n1 disk"}
LUKS_ROOT = {"/dev/mapper/root": f"/dev/mapper/root crypt\n{SDA_PARTITION}"}
LVM_TREE = f"/dev/mapper/vg-root lvm\n/dev/mapper/cryptlvm crypt\n{SDA_PARTITION}"
LVM_ROOT = {"/dev/mapper/vg-root": LVM_TREE}
BY_ID = "disk/by-id/nvme-Samsung_SSD_0001"
NVME = {"/dev/nvme0n1": "/dev/nvme0n1 disk"}
NVME_ALIAS = {f"/dev/{BY_ID}": "/dev/nvme0n1 disk"}
SDA = {"/dev/sda": "/dev/sda disk"}
SDB = {"/dev/sdb": "/dev/sdb disk"}
LOOP = {"/dev/loop0": "/dev/loop0 loop"}

REFUSED = {
    "plain": ("nvme0n1", "/dev/nvme0n1p2", NVME_ROOT | NVME),
    "by-id": (BY_ID, "/dev/nvme0n1p2", NVME_ROOT | NVME_ALIAS),
    "luks": ("sda", "/dev/mapper/root", LUKS_ROOT | SDA),
    "lvm-on-luks": ("sda", "/dev/mapper/vg-root", LVM_ROOT | SDA),
}
ACCEPTED = {
    "other-disk": ("sdb", "/dev/nvme0n1p2", NVME_ROOT | SDB),
    "loop": ("loop0", "/dev/mapper/root", LUKS_ROOT | LOOP),
    "overlay-root": ("sdb", "overlay", SDB),
}


class TestRootDiskRefusal:
    @pytest.fixture
    def choose(self, fake_runner, answers, monkeypatch):
        monkeypatch.setattr(device, "is_block_device", lambda _path: True)

        def setup(answer: str, root: str, trees: dict[str, str]) -> None:
            answers(answer)
            fake_runner.outputs["findmnt -nvo SOURCE /"] = root
            for path in sorted(trees, key=len, reverse=True):
                fake_runner.outputs[f"lsblk -nrpso NAME,TYPE {path}"] = trees[path]

        return setup

    @pytest.mark.parametrize("case", REFUSED.values(), ids=REFUSED.keys())
    def test_root_disk_is_refused(self, choose, fake_runner, case):
        choose(*case)
        with pytest.raises(LimError, match=re.escape(f"/dev/{case[0]}")):
            device.select_unmounted_device()
        programs = {command[0] for command in fake_runner.commands()}
        assert programs <= {"lsblk", "findmnt"}

    def test_a_root_source_without_node_is_found_by_its_number(
        self, choose, fake_runner, monkeypatch
    ):
        choose("sda", "/dev/root", {"/dev/block/8:2": SDA_PARTITION} | SDA)
        monkeypatch.setattr(device, "is_block_device", lambda path: path != "/dev/root")
        fake_runner.outputs["findmnt -nvo MAJ:MIN /"] = "8:2"
        with pytest.raises(LimError, match="/dev/sda"):
            device.select_device()

    @pytest.mark.parametrize("case", ACCEPTED.values(), ids=ACCEPTED.keys())
    def test_other_device_is_accepted(self, choose, case):
        choose(*case)
        assert device.select_device() == Device(case[0])


def test_is_mounted(fake_runner):
    fake_runner.outputs["mount"] = (
        "/dev/sda1 on /boot type vfat (rw)\n/dev/mapper/x on /media/x type btrfs (rw)"
    )
    assert device.is_mounted("/dev/sda1")
    assert device.is_mounted("/media/x")
    assert not device.is_mounted("/dev/sdb")


def test_device_with_a_mounted_mapper_child_is_refused(fake_runner, monkeypatch):
    monkeypatch.setattr(device, "select_whole_disk", lambda: Device("sda"))
    fake_runner.outputs["lsblk -nr -o MOUNTPOINT /dev/sda"] = "\n\n/mnt\n"
    with pytest.raises(LimError, match="already mounted"):
        device.select_unmounted_device()


def test_device_without_mounts_is_selected(fake_runner, monkeypatch):
    monkeypatch.setattr(device, "select_whole_disk", lambda: Device("sda"))
    fake_runner.outputs["lsblk -nr -o MOUNTPOINT /dev/sda"] = "\n\n\n"
    assert device.select_unmounted_device().path == "/dev/sda"


class TestBusyReason:
    def test_a_free_device_has_none(self):
        assert device.busy_reason(os.devnull) == ""

    def test_a_held_device_opens_shared_but_not_exclusively(self, monkeypatch):
        shared_open = os.open

        def kernel_open(path, flags):
            if flags & os.O_EXCL:
                raise OSError(errno.EBUSY, os.strerror(errno.EBUSY))
            return shared_open(path, flags)

        monkeypatch.setattr(os, "open", kernel_open)
        assert device.busy_reason(os.devnull) == os.strerror(errno.EBUSY)

    def test_a_device_that_cannot_be_opened_counts_as_busy(self, tmp_path):
        assert device.busy_reason(str(tmp_path / "unplugged")) == os.strerror(errno.ENOENT)


class TestDiskSequence:
    @pytest.mark.parametrize("name", ["sda", "sda1"])
    def test_a_partition_has_the_number_of_its_disk(self, tmp_path, monkeypatch, name):
        disk = tmp_path / "devices/sda"
        (disk / "sda1").mkdir(parents=True)
        (disk / "sda1/partition").write_text("1\n")
        (disk / "diskseq").write_text("42\n")
        (tmp_path / name).symlink_to(next(tmp_path.rglob(name)))
        monkeypatch.setattr(device, "SYS_CLASS_BLOCK_PATH", tmp_path)
        assert device.disk_sequence(f"/dev/{name}") == "42"

    def test_a_disk_without_a_number_is_refused(self, tmp_path, monkeypatch):
        monkeypatch.setattr(device, "SYS_CLASS_BLOCK_PATH", tmp_path)
        with pytest.raises(LimError, match="which disk /dev/sda is"):
            device.disk_sequence("/dev/sda")

    def test_a_disk_pulled_out_during_the_question_ends_as_a_lim_error(self, tmp_path):
        with pytest.raises(LimError, match="sda is gone"):
            device.hold_name(str(tmp_path / "sda"))


@pytest.mark.usefixtures("by_id")
class TestWritePlan:
    @pytest.fixture
    def by_id(self, monkeypatch, tmp_path):
        folder = tmp_path / "by-id"
        folder.mkdir()
        monkeypatch.setattr(write_plan, "BY_ID_DIRECTORY", folder)
        return folder

    def test_by_id_aliases_are_the_links_resolving_to_the_device(self, by_id, tmp_path):
        (by_id / "usb-Stick_1").symlink_to(tmp_path / "sda")
        (by_id / "usb-Other_2").symlink_to(tmp_path / "sdb")
        assert write_plan.by_id_aliases(str(tmp_path / "sda")) == [str(by_id / "usb-Stick_1")]
        assert write_plan.by_id_aliases(str(tmp_path / "loop0")) == []

    @pytest.mark.parametrize("typed", ["sdb", "/dev/sdb", ""])
    def test_a_wrong_typed_name_aborts(self, fake_runner, answers, typed):
        answers(typed)
        with pytest.raises(LimError, match="typed name is not"):
            write_plan.confirm_plan(Device("sda"), write_plan.ERASES_DEVICE)
        assert {command[0] for command in fake_runner.commands()} == {"lsblk"}

    def test_a_mounted_device_is_refused_before_the_plan(self, fake_runner, capsys):
        fake_runner.outputs["lsblk -nr -o MOUNTPOINT /dev/sda"] = "\n/run/live/medium"
        with pytest.raises(LimError, match="/dev/sda is already mounted"):
            write_plan.confirm_plan(Device("sda"), write_plan.ERASES_DEVICE)
        assert capsys.readouterr().out == ""

    def test_a_device_another_program_holds_is_refused_before_the_plan(self, fake_runner, capsys):
        fake_runner.busy.add("/dev/sda")
        with pytest.raises(LimError, match="/dev/sda is not free"):
            write_plan.confirm_plan(Device("sda"), write_plan.ERASES_DEVICE)
        assert capsys.readouterr().out == ""

    @pytest.mark.parametrize("typed", ["sda", "/dev/sda"])
    def test_the_typed_device_name_continues_and_is_held(self, fake_runner, answers, typed):
        answers(typed)
        confirmed = write_plan.confirm_plan(Device("sda"), write_plan.REWRITES_BOOT)
        assert confirmed == PluggedDisk("sda", "plugged")
        assert fake_runner.held == ["/dev/sda"]

    def test_a_disk_swapped_while_lim_opens_it_is_refused(self, fake_runner, answers, monkeypatch):
        monkeypatch.setattr(write_plan, "hold_name", fake_runner.swapped.add)
        answers("sda")
        with pytest.raises(LimError, match="no longer the disk you confirmed"):
            write_plan.confirm_plan(Device("sda"), write_plan.ERASES_DEVICE)
