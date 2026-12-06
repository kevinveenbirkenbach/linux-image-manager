from pathlib import Path

import pytest

from tests.e2e.qemu import builder, config, harness, timing, tor_net
from tests.e2e.vm.test_qemu_harness_unit import _spec


def _flag_values(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, part in enumerate(argv) if part == flag]


class TestAcceleratorArgs:
    def test_aarch64_under_tcg_emulates_the_pi4_cpu(self):
        argv = config.qemu_argv(_spec(arch="aarch64", accel="tcg"))
        assert _flag_values(argv, "-cpu") == ["cortex-a72"]
        assert _flag_values(argv, "-accel") == ["tcg"]
        assert _flag_values(argv, "-machine") == ["virt"]

    def test_kvm_passes_the_host_cpu_exactly_once(self):
        for arch in ("x86_64", "aarch64"):
            argv = config.qemu_argv(_spec(arch=arch, accel="kvm"))
            assert _flag_values(argv, "-cpu") == ["host"]
            assert _flag_values(argv, "-accel") == ["kvm"]

    def test_guest_gets_the_requested_cpu_count(self):
        assert _flag_values(config.qemu_argv(_spec(cpus=3)), "-smp") == ["3"]

    def test_guest_cpus_stay_within_bounds(self):
        assert timing.guest_cpus(None) == 1
        assert timing.guest_cpus(1) == 1
        assert timing.guest_cpus(64) == timing.MAX_GUEST_CPUS


class TestForeignArch:
    def test_same_arch_is_native_across_host_spellings(self):
        assert not config.is_foreign("x86_64", "x86_64")
        assert not config.is_foreign("x86_64", "AMD64")
        assert not config.is_foreign("aarch64", "arm64")

    def test_aarch64_on_x86_is_foreign(self):
        assert config.is_foreign("aarch64", "x86_64")

    def test_foreign_debian_build_needs_user_mode_emulation(self):
        tools = builder.required_build_tools("debian", "aarch64", "host", "x86_64")
        assert "qemu-aarch64-static" in tools
        assert "debootstrap" in tools

    def test_native_debian_build_needs_no_emulation(self):
        tools = builder.required_build_tools("debian", "x86_64", "host", "x86_64")
        assert not any(tool.startswith("qemu-") for tool in tools)


class TestBootBudget:
    def test_emulation_gets_more_time_than_kvm(self):
        for transport in ("direct", "tor"):
            kvm = timing.boot_budget("kvm", transport)
            tcg = timing.boot_budget("tcg", transport)
            assert tcg.unlock_timeout > kvm.unlock_timeout
            assert tcg.ssh_attempt_timeout >= kvm.ssh_attempt_timeout

    def test_tor_waits_longer_than_direct(self):
        direct = timing.boot_budget("kvm", "direct")
        tor = timing.boot_budget("kvm", "tor")
        assert tor.unlock_timeout > direct.unlock_timeout
        assert tor.initial_delivery_delay > direct.initial_delivery_delay

    def test_every_budget_leaves_room_for_a_delivery(self):
        for accel in ("kvm", "tcg"):
            for transport in ("direct", "tor"):
                budget = timing.boot_budget(accel, transport)
                spent = budget.initial_delivery_delay + budget.ssh_attempt_timeout
                assert spent < budget.unlock_timeout

    def test_unknown_combination_raises(self):
        with pytest.raises(ValueError, match="No boot budget"):
            timing.boot_budget("hvf", "direct")


class TestBuilderChoice:
    def test_arch_without_pacstrap_builds_in_a_container(self):
        assert builder.choose_builder("arch", has_pacstrap=False) == "container"
        assert builder.choose_builder("arch", has_pacstrap=True) == "host"
        assert builder.choose_builder("debian", has_pacstrap=False) == "host"

    def test_container_build_requires_docker_only(self):
        assert builder.required_build_tools("arch", "x86_64", "container", "x86_64") == ["docker"]

    def test_container_build_rejects_foreign_arch(self):
        with pytest.raises(ValueError, match="x86_64"):
            builder.required_build_tools("arch", "aarch64", "container", "x86_64")


def _cfg(tmp_path: Path, **overrides) -> harness.HarnessConfig:
    repo_root = Path(harness.__file__).resolve().parents[3]
    return harness.HarnessConfig(repo_root=repo_root, work_dir=tmp_path, **overrides)


class TestBuildArgv:
    def test_container_mounts_work_and_repo_at_identical_paths(self, tmp_path):
        cfg = _cfg(tmp_path, builder="container")
        argv = harness.build_argv(cfg, ["WORK_DIR", "PASSPHRASE"])
        volumes = _flag_values(argv, "--volume")
        assert f"{tmp_path}:{tmp_path}" in volumes
        assert f"{cfg.repo_root}:{cfg.repo_root}:ro" in volumes
        assert "/dev:/dev" in volumes
        assert "--privileged" in argv

    def test_container_forwards_secrets_by_name_only(self, tmp_path):
        argv = harness.build_argv(_cfg(tmp_path, builder="container"), ["PASSPHRASE"])
        assert _flag_values(argv, "--env") == ["PASSPHRASE"]
        assert not any("=" in value for value in _flag_values(argv, "--env"))

    def test_container_entry_script_exists(self, tmp_path):
        argv = harness.build_argv(_cfg(tmp_path, builder="container"), ["WORK_DIR"])
        assert Path(argv[-1]).is_file()
        assert argv[-3] == builder.ARCH_CONTAINER_IMAGE

    def test_host_build_runs_the_os_script_via_sudo(self, tmp_path, monkeypatch):
        monkeypatch.setattr(harness.os, "geteuid", lambda: 1000)
        argv = harness.build_argv(_cfg(tmp_path, os_family="debian"), ["WORK_DIR", "ARCH"])
        assert argv[:3] == ["sudo", "-n", "--preserve-env=WORK_DIR,ARCH"]
        assert Path(argv[-1]).name == "debian.sh"
        assert Path(argv[-1]).is_file()

    def test_host_build_as_root_skips_sudo(self, tmp_path, monkeypatch):
        monkeypatch.setattr(harness.os, "geteuid", lambda: 0)
        argv = harness.build_argv(_cfg(tmp_path), ["WORK_DIR"])
        assert argv[0] == "bash"


class TestTorBootstrapRetry:
    def test_one_flaky_bootstrap_is_retried(self):
        outcomes = [RuntimeError("tor client did not bootstrap in time."), None]
        resets: list[int] = []

        def attempt() -> None:
            outcome = outcomes.pop(0)
            if outcome is not None:
                raise outcome

        tor_net.bootstrap_with_retry(attempt, lambda: resets.append(1), 2)
        assert resets == [1]
        assert outcomes == []

    def test_exhausted_retries_blame_the_network_with_every_reason(self):
        reasons = iter(["first stall", "second stall"])

        def attempt() -> None:
            raise RuntimeError(next(reasons))

        with pytest.raises(RuntimeError, match="not a lim unlock failure") as error:
            tor_net.bootstrap_with_retry(attempt, lambda: None, 2)
        assert "attempt 1/2: first stall" in str(error.value)
        assert "attempt 2/2: second stall" in str(error.value)
