import pytest

from lim.core.errors import LimError
from lim.image import crossarch


def _no_handler(_architecture):
    return False


class TestCrossArch:
    def test_native_arm_is_ok(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        crossarch.ensure_ready(None)

    def test_aarch64_host_runs_armv7_images(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        crossarch.ensure_ready("armv7")

    def test_armv7_host_runs_armv7_images(self, monkeypatch):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv7l")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        crossarch.ensure_ready("armv7")

    def test_armv7_host_without_aarch64_handler_refuses_arm64_image(self, monkeypatch, answers):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv7l")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        answers("n")
        with pytest.raises(LimError, match="Cross-architecture"):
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
        with pytest.raises(LimError, match="Cross-architecture"):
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
        with pytest.raises(LimError, match="Cross-architecture"):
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
