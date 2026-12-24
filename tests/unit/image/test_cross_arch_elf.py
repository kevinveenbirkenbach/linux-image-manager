import struct

import pytest

from lim.core.errors import LimError
from lim.image import crossarch

ELF32_HEADER_SIZE = 52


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
    return _aeabi_section(b"\x01" + struct.pack("<I", 5 + len(tags)) + tags)


def _file_scope(declared_size):
    return _aeabi_section(b"\x01" + struct.pack("<I", declared_size) + bytes([6, 6]))


def _aeabi_section(file_scope):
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
            _arm_elf(_file_scope(6)),
            _arm_elf(_file_scope(100)),
        ],
    )
    def test_unreadable_attributes_fall_back_to_armv7(self, tmp_path, data):
        assert crossarch.image_architecture(_image_with_env(tmp_path, data)) == "armv7"

    def test_cpu_arch_ending_at_the_scope_end_counts(self, tmp_path):
        root = _image_with_env(tmp_path, _arm_elf(_file_scope(7)))
        assert crossarch.image_architecture(root) == "armv6"

    @pytest.mark.parametrize("size", [4, 6, 19, 20, ELF32_HEADER_SIZE - 1])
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
        with pytest.raises(LimError, match="cannot run the programs"):
            crossarch.ensure_ready(crossarch.image_architecture(root))
