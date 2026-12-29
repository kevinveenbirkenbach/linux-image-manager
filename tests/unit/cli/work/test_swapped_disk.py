import pytest

from lim.core import ui


def test_a_disk_swapped_after_the_last_question_is_not_written(
    dialogue, fake_runner, monkeypatch, capsys
):
    end = ui.last_question

    def swap() -> None:
        fake_runner.swapped.add("/dev/sda")
        end()

    monkeypatch.setattr(ui, "last_question", swap)
    with pytest.raises(SystemExit) as stopped:
        dialogue.run()
    assert stopped.value.code == 1
    assert "/dev/sda is no longer the disk you confirmed" in "".join(capsys.readouterr())
    on_the_disk = [cmd for cmd in fake_runner.find("/dev/sda") if cmd[0] != "lsblk"]
    assert on_the_disk == []
