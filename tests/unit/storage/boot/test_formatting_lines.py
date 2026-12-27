import pytest

from lim.core import luks, runner
from lim.core.errors import LimError
from lim.storage import raid1, single_drive, tables
from tests.unit.storage.conftest import SECOND_UUID, SINGLE_UUID

pytestmark = pytest.mark.usefixtures("one_disk")

DESTROYS = ("swap", "tmp", "plain")
NAMES = {
    "by UUID": f"UUID={SINGLE_UUID}",
    "by PARTUUID": "PARTUUID=part",
    "by kernel name": "/dev/sdb1",
    "by the link of the whole disk": "{links}/by-id/usb-disk",
    "by the kernel name of the whole disk": "/dev/sdb",
    "by a layer between partition and disk": "/dev/md0",
    "by a link with a second slash": f"{{links}}/by-uuid//{SINGLE_UUID}",
    "by the name lim opens it with": "/dev/mapper/{closed}",
    "by the name it is open with": "/dev/mapper/by-hand",
    "by the link of the name it gets": "{links}/by-id/dm-name-{closed}",
    "by the longer link of the name it gets": (
        f"{{links}}/by-id/dm-uuid-CRYPT-LUKS2-{SINGLE_UUID.replace('-', '')}-{{closed}}"
    ),
    "by the link of the name it gets with LUKS1": (
        f"{{links}}/by-id/dm-uuid-CRYPT-LUKS1-{SINGLE_UUID.replace('-', '')}-{{closed}}"
    ),
    "by a label with brackets": "LABEL=photos(1)",
    "by a partition label with a slash": "PARTLABEL=a/b",
    "by the UUID of the file system inside": "UUID=inside",
    "by a volume inside": "/dev/mapper/group-volume",
}


@pytest.fixture
def named(fake_runner, disk_link):
    disk_link("by-partuuid/part", "/dev/sdb1")
    disk_link("by-id/usb-disk", "/dev/sdb")
    disk_link("by-uuid/inside", "/dev/mapper/by-hand")
    disk_link("by-label/photos\\x281\\x29", "/dev/mapper/by-hand")
    disk_link("by-partlabel/a\\x2fb", "/dev/sdb1")
    stack = "/dev/sdb1 part\n/dev/md0 raid1\n/dev/sdb disk"
    fake_runner.outputs["-nrpso NAME,TYPE /dev/sdb1"] = stack
    opened = "/dev/sdb1 part\n/dev/mapper/by-hand crypt\n/dev/mapper/group-volume lvm"
    fake_runner.outputs["-nrpo NAME,TYPE /dev/sdb1"] = opened


@pytest.mark.usefixtures("named")
@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside the right line"])
@pytest.mark.parametrize("source", NAMES.values(), ids=NAMES.keys())
@pytest.mark.parametrize("kind", DESTROYS)
def test_a_line_that_would_format_the_chosen_disk_is_refused(
    fake_runner, answers, kind, source, beside
):
    right = f"data UUID={SINGLE_UUID} /key luks\n" if beside else ""
    closed = "data" if beside else f"encrypteddrive-{SINGLE_UUID}"
    source = source.format(links=tables.DISK_LINKS, closed=closed)
    text = f"{right}other {source} /dev/urandom {kind}\n"
    luks.CRYPTTAB_PATH.write_text(text)
    answers("sdb")
    with pytest.raises(LimError, match=f"With {kind}, the start can destroy") as refused:
        single_drive.mount_on_boot()
    advice = str(refused.value).split("\n")[0]
    assert SINGLE_UUID not in advice
    assert luks.CRYPTTAB_PATH.read_text() == text
    assert fake_runner.find("luksAddKey") == []


DISK = f"UUID={SINGLE_UUID}"
RARE = {
    "a wide blank in the name": "n PARTLABEL=my\u00a0disk /dev/urandom swap\n",
    "a wide blank in the key path": f"n {DISK} /my\u00a0key swap\n",
    "a lone carriage return before it": f"# note\rn {DISK} /dev/urandom swap\n",
    "a zero byte before it": f"# note\0n {DISK} /dev/urandom swap\n",
    "a label that is no UTF-8": "n LABEL=B\udcfccher /dev/urandom swap\n",
    "a dot in the path": f"n {{links}}/by-uuid/./{SINGLE_UUID} /dev/urandom swap\n",
    "quotes inside the name": 'n PARTLABEL=a="b" /dev/urandom swap\n',
    "a mapper path that is a link": "n LABEL=real /dev/urandom swap\n",
    "a path that lsblk escapes": "n /dev/sdb1 /dev/urandom swap\n",
}


@pytest.fixture
def rarely_named(fake_runner, disk_link):
    disk_link("by-partlabel/my\u00a0disk", "/dev/sdb")
    disk_link("by-label/B\\xfccher", "/dev/sdb")
    disk_link("by-partlabel/a=\\x22b\\x22", "/dev/sdb")
    disk_link("mapper/node", "/dev/dm-3")
    disk_link("by-label/real", "/dev/dm-3")
    below = "/dev/sdb\\x5cx20 part\n/dev/sdb disk"
    fake_runner.outputs["-nrpso NAME,TYPE /dev/sdb1"] = below
    above = f"{tables.DISK_LINKS}/mapper/node crypt"
    fake_runner.outputs["-nrpo NAME,TYPE /dev/sdb1"] = above


@pytest.mark.usefixtures("rarely_named")
@pytest.mark.parametrize("text", RARE.values(), ids=RARE.keys())
def test_a_rare_spelling_hides_no_formatting_line(fake_runner, answers, text):
    written = text.format(links=tables.DISK_LINKS).encode(errors="surrogateescape")
    luks.CRYPTTAB_PATH.write_bytes(written)
    answers("sdb")
    with pytest.raises(LimError, match="With swap, the start can destroy"):
        single_drive.mount_on_boot()
    assert luks.CRYPTTAB_PATH.read_bytes() == written
    assert fake_runner.find("luksAddKey") == []


@pytest.fixture
def linked_while_open(fake_runner, disk_link, monkeypatch):
    run = fake_runner.run

    def opening(cmd, **options):
        if "luksOpen" in cmd:
            path, name = cmd[cmd.index("luksOpen") + 1 :][:2]
            disk = path.removeprefix("/dev/")
            fake_runner.success_by_fragment[f"cryptsetup status {name}"] = True
            for link in ("by-label/photos", "by-uuid/inside", "by-id/dm-name-photos"):
                disk_link(f"{link}-{disk}", f"/dev/mapper/{name}")
        return run(cmd, **options)

    monkeypatch.setattr(runner, "run", opening)


@pytest.mark.usefixtures("linked_while_open")
@pytest.mark.parametrize(
    "source", ["LABEL=photos-sdb1", "UUID=inside-sdb1", "{links}/by-id/dm-name-photos-sdb1"]
)
@pytest.mark.parametrize("kind", DESTROYS)
def test_a_name_that_exists_only_while_the_disk_is_open_is_refused(
    fake_runner, answers, kind, source
):
    text = f"other {source.format(links=tables.DISK_LINKS)} /dev/urandom {kind}\n"
    luks.CRYPTTAB_PATH.write_text(text)
    answers("sdb")
    with pytest.raises(LimError, match=f"With {kind}, the start can destroy"):
        single_drive.mount_on_boot()
    assert luks.CRYPTTAB_PATH.read_text() == text
    assert not luks.FSTAB_PATH.exists()
    assert fake_runner.find("luksAddKey") != []
    assert list(luks.LUKS_KEY_DIRECTORY.iterdir()) == []
    assert fake_runner.find("luksRemoveKey", "/dev/sdb1") != []
    opened, closed = fake_runner.find("luksOpen"), fake_runner.find("luksClose")
    assert len(opened) == len(closed) == 1


@pytest.mark.usefixtures("named")
@pytest.mark.parametrize("source", ["/dev/sda3", "UUID=elsewhere", "PARTUUID=other", "LABEL=gone"])
@pytest.mark.parametrize("kind", DESTROYS)
def test_a_formatting_line_of_another_disk_stays_and_stops_nothing(
    disk_link, answers, kind, source
):
    disk_link("by-uuid/elsewhere", "/dev/sda3")
    disk_link("by-partuuid/other", "/dev/sda3")
    text = f"other {source} /dev/urandom {kind}\n"
    luks.CRYPTTAB_PATH.write_text(text)
    answers("sdb")
    single_drive.mount_on_boot()
    written = luks.CRYPTTAB_PATH.read_text()
    assert written.startswith(text)
    assert f"UUID={SINGLE_UUID}" in written


@pytest.mark.usefixtures("linked_while_open")
def test_a_name_that_only_the_second_open_disk_has_is_refused(fake_runner, answers):
    fake_runner.success_by_fragment["isLuks /dev/sdb"] = True
    fake_runner.success_by_fragment["isLuks /dev/sdc"] = True
    text = "other LABEL=photos-sdc /dev/urandom swap\n"
    luks.CRYPTTAB_PATH.write_text(text)
    answers("sdb", "sdc")
    with pytest.raises(LimError, match="With swap, the start can destroy"):
        raid1.mount_on_boot()
    assert luks.CRYPTTAB_PATH.read_text() == text
    assert len(fake_runner.find("luksOpen")) == len(fake_runner.find("luksClose")) == 2


def test_a_line_for_the_second_disk_stops_before_the_first_gets_a_key(fake_runner, answers):
    fake_runner.success_by_fragment["isLuks /dev/sdc"] = True
    text = f"other UUID={SECOND_UUID} /dev/urandom swap\n"
    luks.CRYPTTAB_PATH.write_text(text)
    answers("sdb", "sdc")
    with pytest.raises(LimError, match="With swap, the start can destroy"):
        raid1.mount_on_boot()
    assert luks.CRYPTTAB_PATH.read_text() == text
    assert fake_runner.find("luksAddKey") == []
