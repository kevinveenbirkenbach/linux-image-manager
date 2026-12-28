import signal

import pytest

from lim.core.errors import LimError
from tests.unit.image.initramfs._boot_update_image import ended_by, handlers_at

NEW_SLOT = 2


@pytest.mark.parametrize("command", ["bind", "luksDump", "list"])
def test_a_stop_while_the_new_slot_is_added_removes_it_again(image, monkeypatch, command):
    stopped = []

    def stopping(original):
        def call(cmd, **options):
            result = original(cmd, **options)
            if command in cmd and NEW_SLOT in image.luks.slots and not stopped:
                stopped.append(command)
                raise KeyboardInterrupt
            return result

        return call

    monkeypatch.setattr(image.luks, "run", stopping(image.luks.run))
    monkeypatch.setattr(image.luks, "output", stopping(image.luks.output))
    assert ended_by(image.update) is KeyboardInterrupt
    assert stopped == [command]
    assert sorted(image.luks.slots) == [0, 1]


def _finish(_root):
    return None


def _fail(_root):
    raise LimError("rebuild failed")


@pytest.mark.usefixtures("quiet_signals")
@pytest.mark.parametrize(
    ("rebuild", "listed", "removed"),
    [(_finish, "sss", 1), (_fail, "sss", NEW_SLOT), (_finish, "tang", NEW_SLOT)],
    ids=["replaced", "undone", "unchecked"],
)
def test_no_stop_signal_reaches_the_removal_of_a_keyslot(
    image, monkeypatch, rebuild, listed, removed
):
    image.luks.listed_pin = listed
    image.at_rebuild(monkeypatch, lambda: rebuild(None))
    handlers = handlers_at(monkeypatch, image.luks, "run", "unbind")
    ended_by(image.update)
    assert image.unbound() == [removed]
    assert handlers == [{signal.SIG_IGN}]
