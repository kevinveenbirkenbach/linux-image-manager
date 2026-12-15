import os
import pwd

from tests.e2e.fixtures import account


class FailingAccountRun:
    def __init__(self, monkeypatch, sudo_output: str, failure: Exception):
        self.sudo_calls: list[list[str]] = []
        self.dialogs: list[list[str]] = []
        self.sudo_output = sudo_output
        self.failure = failure
        monkeypatch.setattr(account, "sudo", self.sudo)
        monkeypatch.setattr(account, "run_dialog", self.dialog)

    def sudo(self, argv: list[str], _stdin: bytes | None) -> str:
        self.sudo_calls.append(argv)
        return self.sudo_output

    def dialog(self, argv: list[str], **_options) -> None:
        self.dialogs.append(argv)
        raise self.failure

    def assert_ran_as_a_removed_throwaway(self) -> None:
        created = next(argv[-1] for argv in self.sudo_calls if argv[0] == "useradd")
        assert created != pwd.getpwuid(os.geteuid()).pw_name
        argv = self.dialogs[0]
        assert f"SUDO_USER={created}" in argv
        homes = [item for item in argv if item.startswith("HOME=")]
        assert homes == [f"HOME={account.HOME_BASE / created}"]
        assert self.sudo_calls[-1] == ["userdel", "--remove", created]
