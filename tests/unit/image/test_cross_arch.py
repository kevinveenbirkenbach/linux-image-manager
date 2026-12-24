import pytest

from lim.core.errors import LimError
from lim.image import crossarch

PROBE = "aarch32-probe"


@pytest.fixture(autouse=True)
def _fresh_aarch32_probe():
    crossarch.aarch32_executes.cache_clear()
    yield
    crossarch.aarch32_executes.cache_clear()


def _no_handler(_architecture):
    return False


class TestCrossArch:
    def test_native_arm_is_ok(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        crossarch.ensure_ready(None)

    @pytest.mark.parametrize("architecture", ["armv7", "armv6"])
    def test_aarch64_host_failing_the_probe_without_arm_handler_refuses_32bit_image(
        self, monkeypatch, answers, fake_runner, architecture
    ):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        fake_runner.success_by_fragment[PROBE] = False
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        answers("n")
        with pytest.raises(LimError, match="cannot run the programs"):
            crossarch.ensure_ready(architecture)

    @pytest.mark.parametrize("architecture", ["armv7", "armv6"])
    def test_aarch64_host_failing_the_probe_with_arm_handler_builds_32bit_image(
        self, monkeypatch, fake_runner, architecture
    ):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        fake_runner.success_by_fragment[PROBE] = False
        monkeypatch.setattr(crossarch, "_entry_enabled", lambda entry: entry.name == "qemu-arm")
        crossarch.ensure_ready(architecture)

    @pytest.mark.parametrize("architecture", ["armv7", "armv6"])
    def test_aarch64_host_running_the_probe_runs_32bit_image_natively(
        self, monkeypatch, fake_runner, architecture
    ):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        fake_runner.success_by_fragment[PROBE] = True
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        crossarch.ensure_ready(architecture)

    def test_host_refusing_to_exec_the_probe_is_not_native(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")

        def exec_format_error(_cmd, **_kwargs):
            raise OSError(8, "Exec format error")

        monkeypatch.setattr(crossarch.runner, "succeeds", exec_format_error)
        assert crossarch.runs_natively("armv7") is False

    def test_a_probe_that_qemu_runs_is_not_native(self, monkeypatch, fake_runner):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        fake_runner.success_by_fragment[PROBE] = True
        monkeypatch.setattr(crossarch, "_entry_enabled", lambda entry: entry.name == "qemu-arm")
        assert crossarch.runs_natively("armv7") is False

    def test_aarch32_probe_runs_once_per_process(self, monkeypatch, fake_runner):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        fake_runner.success_by_fragment[PROBE] = True
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        assert crossarch.runs_natively("armv7") is True
        assert crossarch.runs_natively("armv6") is True
        assert len(fake_runner.find(PROBE)) == 1

    @pytest.mark.parametrize("machine", ["armv7l", "armv8l"])
    @pytest.mark.parametrize("architecture", ["armv7", "armv6"])
    def test_32bit_arm_host_runs_32bit_images(self, monkeypatch, machine, architecture):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: machine)
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        crossarch.ensure_ready(architecture)

    def test_armv6_host_runs_armv6_images(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv6l")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        crossarch.ensure_ready("armv6")

    def test_armv6_host_without_arm_handler_refuses_armv7_image(self, monkeypatch, answers):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv6l")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        answers("n")
        with pytest.raises(LimError, match="cannot run the programs"):
            crossarch.ensure_ready("armv7")

    def test_armv7_host_without_aarch64_handler_refuses_arm64_image(self, monkeypatch, answers):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv7l")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        answers("n")
        with pytest.raises(LimError, match="cannot run the programs"):
            crossarch.ensure_ready("aarch64")

    def test_armv7_host_with_aarch64_handler_builds_arm64_image(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv7l")
        monkeypatch.setattr(
            crossarch, "qemu_binfmt_enabled", lambda architecture: architecture == "aarch64"
        )
        crossarch.ensure_ready("aarch64")

    def test_cross_arch_with_binfmt_ok(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "x86_64")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", lambda _architecture: True)
        crossarch.ensure_ready(None)

    def test_declined_auto_install_raises(self, monkeypatch, answers):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "x86_64")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        answers("n")
        with pytest.raises(LimError, match="cannot run the programs"):
            crossarch.ensure_ready(None)

    def test_auto_install_success_proceeds(self, monkeypatch, answers):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "x86_64")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        monkeypatch.setattr(crossarch, "auto_enable", lambda _architecture: True)
        answers("y")
        crossarch.ensure_ready("aarch64")

    def test_auto_install_failure_raises(self, monkeypatch, answers):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "x86_64")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        monkeypatch.setattr(crossarch, "auto_enable", lambda _architecture: False)
        answers("y")
        with pytest.raises(LimError, match="cannot run the programs"):
            crossarch.ensure_ready("aarch64")

    def test_auto_enable_uses_detected_manager_and_registers(self, monkeypatch, fake_runner):
        monkeypatch.setattr(
            crossarch.shutil, "which", lambda tool: "/bin/pacman" if tool == "pacman" else None
        )
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", lambda _architecture: True)
        assert crossarch.auto_enable("aarch64") is True
        assert fake_runner.find("pacman", "-S", "qemu-user-static-binfmt")
        assert fake_runner.find("systemctl", "restart", "systemd-binfmt")

    def test_auto_enable_without_manager_returns_false(self, monkeypatch):
        monkeypatch.setattr(crossarch.shutil, "which", lambda _tool: None)
        assert crossarch.auto_enable("aarch64") is False

    @pytest.mark.parametrize(
        ("content", "expected"),
        [
            ("enabled\ninterpreter /usr/bin/qemu-aarch64-static\n", True),
            ("disabled\ninterpreter /usr/bin/qemu-aarch64-static\n", False),
            ("disabled\ninterpreter /opt/enabled/qemu-aarch64-static\n", False),
            ("", False),
        ],
    )
    def test_binfmt_entry_status_line_decides(self, tmp_path, content, expected):
        entry = tmp_path / "qemu-aarch64"
        entry.write_text(content)
        assert crossarch._entry_enabled(entry) is expected
