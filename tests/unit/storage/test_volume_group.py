import re
import shlex

import pytest

from lim.core import runner
from lim.core.errors import LimError
from lim.storage import common, raid1, single_drive
from tests.unit.storage.test_setup import RAID1_ANSWERS

GROUP_UUID = "0yRquN-2bes-p89C-ke40-QcdF-KaP4-tX1lud"
MEMBERS = f"vg_uuid={GROUP_UUID}"
MAPPER = "/dev/mapper/disk"
CLOSE_GROUP = ["vgchange", "--activate", "n", "--select", MEMBERS]
CLOSE_DISK = ["cryptsetup", "luksClose", "disk"]

pytestmark = pytest.mark.usefixtures("block_devices")


@pytest.fixture
def opened(fake_runner):
    fake_runner.success_by_fragment["cryptsetup status disk"] = True
    fake_runner.outputs[f"NAME,TYPE {MAPPER}"] = (
        f"{MAPPER} crypt\n/dev/mapper/data-one lvm\n/dev/mapper/data-pool lvm"
    )
    fake_runner.outputs["vg_uuid,vg_name"] = f"{GROUP_UUID} data"
    fake_runner.outputs["pv_name,pv_pe_alloc_count"] = f"{MAPPER} 10"
    fake_runner.outputs["lv_dm_path,lv_layout,lv_device_open"] = (
        "/dev/mapper/data-one linear\n/dev/mapper/data-pool thin,pool open"
    )


def _closing(fake_runner) -> list[list[str]]:
    return [cmd for cmd in fake_runner.commands() if cmd in (CLOSE_GROUP, CLOSE_DISK)]


@pytest.fixture
def empty(fake_runner, monkeypatch):
    def output(cmd, **options):
        if cmd[0] != "blkid":
            return fake_runner.output(cmd, **options)
        if options.get("check") is not False:
            raise LimError("Command failed with code 2")
        return ""

    monkeypatch.setattr(runner, "output", output)


@pytest.mark.usefixtures("one_disk", "empty")
def test_umount_closes_a_disk_without_a_file_system(fake_runner, answers):
    fake_runner.success_by_fragment["cryptsetup status"] = True
    fake_runner.outputs["NAME,TYPE /dev/sdb1"] = f"/dev/sdb1 part\n{MAPPER} crypt"
    answers("sdb")
    single_drive.umount()
    assert _closing(fake_runner) == [CLOSE_DISK]


@pytest.mark.usefixtures("opened")
def test_a_volume_group_linux_started_is_closed_before_its_disk(fake_runner):
    common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_GROUP, CLOSE_DISK]
    assert {"lvs", "pvs", "vgchange"} <= set(fake_runner.required)


@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize(
    ("report", "answer", "holder"),
    [
        (
            "pv_name,pv_pe_alloc_count",
            f"{MAPPER} 10\n/dev/sdc 5",
            f'close the group first, with "{shlex.join(CLOSE_GROUP)}", then run "lim',
        ),
        (
            "lv_dm_path,lv_layout,lv_device_open",
            "/dev/mapper/data-one thin,sparse open\n/dev/mapper/data-pool thin,pool open",
            "/dev/mapper/data-one on it is in use: unmount it or end what uses it first, then run",
        ),
        (
            f"NAME,TYPE {MAPPER}",
            f"{MAPPER} crypt\n/dev/mapper/inner crypt",
            "/dev/mapper/inner (crypt) on it is open too: close that first, then run",
        ),
    ],
    ids=["spread-over-two-disks", "volume-in-use", "another-crypt-layer"],
)
def test_a_disk_that_is_still_used_stays_open_and_says_by_what(fake_runner, report, answer, holder):
    fake_runner.outputs[report] = answer
    with pytest.raises(LimError, match=f"^{MAPPER} stays open, because .*{re.escape(holder)}"):
        common.close_mapping("disk")
    assert _closing(fake_runner) == []


@pytest.mark.usefixtures("opened")
def test_an_empty_second_disk_of_the_group_does_not_keep_the_disk_open(fake_runner):
    fake_runner.outputs["pv_name,pv_pe_alloc_count"] = f"{MAPPER} 10\n/dev/sdc 0"
    common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_GROUP, CLOSE_DISK]


@pytest.mark.usefixtures("opened")
def test_a_group_that_starts_while_the_disk_is_closed_is_closed_too(fake_runner, monkeypatch):
    started = fake_runner.outputs.pop(f"NAME,TYPE {MAPPER}")
    run = fake_runner.run

    def linux_is_faster(cmd, **options):
        done = run(cmd, **options)
        if cmd == CLOSE_DISK and not fake_runner.find("vgchange"):
            fake_runner.outputs[f"NAME,TYPE {MAPPER}"] = started
            done.returncode = 5
        return done

    monkeypatch.setattr(runner, "run", linux_is_faster)
    common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_DISK, CLOSE_GROUP, CLOSE_DISK]


@pytest.mark.usefixtures("opened")
def test_a_volume_that_linux_still_looks_at_does_not_keep_the_disk_open(fake_runner, monkeypatch):
    fake_runner.outputs["lv_dm_path,lv_layout,lv_device_open"] = "/dev/mapper/data-one linear open"

    def linux_is_done():
        fake_runner.outputs["lv_dm_path,lv_layout,lv_device_open"] = "/dev/mapper/data-one linear"

    monkeypatch.setattr(runner, "wait_for_partitions", linux_is_done)
    common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_GROUP, CLOSE_DISK]


@pytest.mark.usefixtures("opened")
def test_a_logical_volume_that_is_not_active_is_not_in_use(fake_runner):
    fake_runner.outputs["lv_dm_path,lv_layout,lv_device_open"] = (
        "/dev/mapper/data-snapshot thin,sparse unknown"
    )
    common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_GROUP, CLOSE_DISK]


@pytest.mark.usefixtures("opened")
def test_a_name_on_the_disk_cannot_steer_the_terminal(fake_runner):
    fake_runner.outputs["lv_dm_path,lv_layout,lv_device_open"] = (
        "/dev/mapper/data-\x1b[2K linear open"
    )
    with pytest.raises(LimError, match=re.escape(r"'/dev/mapper/data-\x1b[2K' on it is in use")):
        common.close_mapping("disk")


@pytest.mark.usefixtures("opened")
def test_a_name_that_is_no_text_does_not_hide_that_the_disk_stays_open(fake_runner, monkeypatch):
    output = fake_runner.output

    def answer(cmd, **options):
        if cmd[0] == "lvs":
            return b"/dev/mapper/data-\xff linear open".decode()
        return output(cmd, **options)

    monkeypatch.setattr(runner, "output", answer)
    with pytest.raises(LimError, match=f"^{MAPPER} stays open, because lim cannot read"):
        common.close_mapping("disk")
    assert _closing(fake_runner) == []


@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize(
    ("report", "answer"),
    [
        ("vg_uuid,vg_name", ""),
        ("vg_uuid,vg_name", GROUP_UUID),
        ("pv_name,pv_pe_alloc_count", f"{MAPPER} 10\nunknown device 5"),
        ("pv_name,pv_pe_alloc_count", f"{MAPPER} many"),
    ],
)
def test_an_answer_of_lvm_that_lim_cannot_read_closes_nothing(fake_runner, report, answer):
    fake_runner.outputs[report] = answer
    with pytest.raises(LimError, match=f"^{MAPPER} stays open, because lim cannot read"):
        common.close_mapping("disk")
    assert _closing(fake_runner) == []


@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize("tool", ["pvs", "lvs"])
def test_a_failed_question_to_lvm_names_the_error_and_the_open_disk(fake_runner, monkeypatch, tool):
    output = fake_runner.output

    def fail(cmd, **options):
        if cmd[0] == tool:
            raise LimError(f"Command failed with code 5: {tool}")
        return output(cmd, **options)

    monkeypatch.setattr(runner, "output", fail)
    said = f"^Command failed with code 5: {tool}\n{MAPPER} stays open, because LVM does not say"
    with pytest.raises(LimError, match=said):
        common.close_mapping("disk")
    assert _closing(fake_runner) == []


@pytest.mark.usefixtures("opened")
def test_a_group_that_linux_does_not_close_says_that_the_disk_stays_open(fake_runner):
    fake_runner.failures.add("vgchange")
    with pytest.raises(LimError, match=f"^{MAPPER} stays open, because the volume group data on"):
        common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_GROUP]


@pytest.mark.usefixtures("opened")
@pytest.mark.parametrize("tool", ["lsblk", "pvs", "lvs"])
def test_a_question_that_fails_once_is_not_hidden(fake_runner, monkeypatch, tool):
    output = fake_runner.output
    failures = [LimError(f"Command failed with code 5: {tool}")]

    def fail_once(cmd, **options):
        if cmd[0] == tool and failures:
            raise failures.pop()
        return output(cmd, **options)

    monkeypatch.setattr(runner, "output", fail_once)
    with pytest.raises(LimError, match=f"^Command failed with code 5: {tool}"):
        common.close_mapping("disk")
    assert _closing(fake_runner) == []


def test_a_disk_that_cryptsetup_does_not_close_is_named(fake_runner):
    fake_runner.success_by_fragment["cryptsetup status disk"] = True
    fake_runner.failures.add("luksClose")
    with pytest.raises(LimError, match=f"^{MAPPER} stays open, because something still uses it"):
        common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_DISK, CLOSE_DISK]


def test_a_question_that_gets_no_answer_does_not_count_as_closed(
    fake_runner, monkeypatch, tmp_path
):
    monkeypatch.setattr(common, "MAPPER_FOLDER", f"{tmp_path}/")
    (tmp_path / "disk").touch()
    common.close_mapping("disk")
    assert _closing(fake_runner) == [CLOSE_DISK]


@pytest.mark.usefixtures("staging", "empty")
def test_a_new_raid1_whose_file_system_cannot_be_read_gets_no_folder(fake_runner, answers, media):
    answers(*RAID1_ANSWERS)
    with pytest.raises(LimError, match="found no file system"):
        raid1.setup()
    assert not media.exists()
    assert fake_runner.find("mkdir") == []
