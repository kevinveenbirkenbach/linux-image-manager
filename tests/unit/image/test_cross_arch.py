import struct

import pytest

from lim.core.errors import LimError
from lim.image import crossarch

ELF32_HEADER_SIZE = 52
PROBE = "aarch32-probe"


@pytest.fixture(autouse=True)
def _fresh_aarch32_probe():
    crossarch.aarch32_executes.cache_clear()
    yield
    crossarch.aarch32_executes.cache_clear()


def _no_handler(_architecture):
    return False


def _elf32_arm_header(section_offset, section_count):
    return struct.pack(
        "<4s5B7xHHIIIIIHHHHHH",
        b"\x7fELF",
        1,
        1,
        1,
        0,
        0,
        2,
        40,
        1,
        0,
        0,
        section_offset,
        0,
        ELF32_HEADER_SIZE,
        0,
        0,
        40,
        section_count,
        0,
    )


def _arm_elf(attributes):
    attributes_header = struct.pack(
        "<10I", 0, 0x70000003, 0, 0, ELF32_HEADER_SIZE, len(attributes), 0, 0, 1, 0
    )
    return (
        _elf32_arm_header(ELF32_HEADER_SIZE + len(attributes), 2)
        + attributes
        + bytes(40)
        + attributes_header
    )


def _attributes(cpu_arch):
    tags = b"\x05ARM1176JZF-S\x00" + bytes([6, cpu_arch, 9, 1])
    file_scope = b"\x01" + struct.pack("<I", 5 + len(tags)) + tags
    aeabi = b"aeabi\x00" + file_scope
    gnu = b"gnu\x00"
    return b"A" + struct.pack("<I", 4 + len(gnu)) + gnu + struct.pack("<I", 4 + len(aeabi)) + aeabi


def _image_with_env(root, data):
    (root / "usr/bin").mkdir(parents=True)
    (root / "usr/bin/env").write_bytes(data)
    return root


class TestArmImageArchitecture:
    @pytest.mark.parametrize(
        ("cpu_arch", "expected"),
        [(6, "armv6"), (7, "armv6"), (9, "armv6"), (8, "armv7"), (10, "armv7"), (14, "armv7")],
    )
    def test_tag_cpu_arch_decides_armv6_or_armv7(self, tmp_path, cpu_arch, expected):
        root = _image_with_env(tmp_path, _arm_elf(_attributes(cpu_arch)))
        assert crossarch.image_architecture(root) == expected

    @pytest.mark.parametrize(
        "data",
        [
            _elf32_arm_header(0, 0),
            _arm_elf(_attributes(6)[:-3]),
            _arm_elf(b"A" + struct.pack("<I", 0) + b"x\x00"),
            _arm_elf(b"B" + _attributes(6)[1:]),
        ],
    )
    def test_unreadable_attributes_fall_back_to_armv7(self, tmp_path, data):
        assert crossarch.image_architecture(_image_with_env(tmp_path, data)) == "armv7"

    @pytest.mark.parametrize("size", [4, 6, 19])
    def test_truncated_elf_header_is_refused(self, tmp_path, size):
        root = _image_with_env(tmp_path, _arm_elf(_attributes(6))[:size])
        with pytest.raises(LimError, match="no ELF binary"):
            crossarch.image_architecture(root)

    def test_armv6l_host_updates_an_armv6_image_without_qemu(self, monkeypatch, tmp_path):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv6l")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        root = _image_with_env(tmp_path, _arm_elf(_attributes(6)))
        crossarch.ensure_ready(crossarch.image_architecture(root))

    def test_armv6l_host_refuses_an_armv7_image(self, monkeypatch, tmp_path, answers):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "armv6l")
        monkeypatch.setattr(crossarch, "qemu_binfmt_enabled", _no_handler)
        root = _image_with_env(tmp_path, _arm_elf(_attributes(10)))
        answers("n")
        with pytest.raises(LimError, match="Cross-architecture"):
            crossarch.ensure_ready(crossarch.image_architecture(root))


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
        with pytest.raises(LimError, match="Cross-architecture"):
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

    def test_aarch32_probe_runs_once_per_process(self, monkeypatch, fake_runner):
        monkeypatch.setattr(crossarch.platform, "machine", lambda: "aarch64")
        fake_runner.success_by_fragment[PROBE] = True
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
        with pytest.raises(LimError, match="Cross-architecture"):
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
