import json

import pytest

from lim.core.errors import LimError
from lim.image.security.tamper import records
from lim.image.security.tamper.records import Package

KERNEL = Package("linux-image", "6.6-1", "/var/cache/apt/archives/linux.deb", "a" * 64)


def test_each_transaction_gets_its_own_record_and_current_names_the_newest(tmp_path):
    first = records.create(tmp_path, (KERNEL,), takes_over=True)
    second = records.create(tmp_path, (), takes_over=False)
    assert first.name != second.name
    assert records.current_name(tmp_path) == second.name
    assert records.load(tmp_path, first.name) == first
    assert records.left_behind(tmp_path) == (first,)
    assert set(records.every(tmp_path)) == {first, second}


def test_finish_deletes_only_the_own_record_and_current(tmp_path):
    left = records.create(tmp_path, (KERNEL,), takes_over=True)
    own = records.create(tmp_path, (), takes_over=True)
    records.finish(tmp_path, own.name)
    assert records.names(tmp_path) == (left.name,)
    assert records.current_name(tmp_path) is None


def test_a_record_that_cannot_be_synced_leaves_nothing_behind(tmp_path, monkeypatch):
    def fail(_fd):
        raise OSError("disk gone")

    monkeypatch.setattr(records.os, "fsync", fail)
    with pytest.raises(OSError, match="disk gone"):
        records.create(tmp_path, (KERNEL,), takes_over=True)
    assert list(records.pending_dir(tmp_path).iterdir()) == []


def test_delete_removes_a_left_behind_record(tmp_path):
    left = records.create(tmp_path, (KERNEL,), takes_over=True)
    records.delete(tmp_path, left.name)
    assert records.names(tmp_path) == ()


def test_current_pointing_outside_the_pending_dir_is_refused(tmp_path):
    records.create(tmp_path, (), takes_over=True)
    (records.pending_dir(tmp_path) / records.CURRENT).write_text("../../boot-files.sha256\n")
    with pytest.raises(LimError, match="no pending record name"):
        records.current_name(tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        lambda data: data.update(extra=1),
        lambda data: data.update(version=2),
        lambda data: data["packages"][0].pop("sha256"),
    ],
)
def test_a_malformed_record_is_refused(tmp_path, change):
    record = records.create(tmp_path, (KERNEL,), takes_over=True)
    path = records.pending_dir(tmp_path) / record.name
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))
    with pytest.raises(LimError, match=r"Pending record|package entry"):
        records.load(tmp_path, record.name)
