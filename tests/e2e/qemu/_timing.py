from dataclasses import dataclass

MAX_GUEST_CPUS = 4


@dataclass(frozen=True)
class BootBudget:
    unlock_timeout: int
    initial_delivery_delay: int
    ssh_attempt_timeout: int
    probe_interval: int | None


_BUDGETS = {
    ("kvm", "direct"): BootBudget(
        unlock_timeout=480,
        initial_delivery_delay=15,
        ssh_attempt_timeout=45,
        probe_interval=2,
    ),
    ("kvm", "tor"): BootBudget(
        unlock_timeout=900,
        initial_delivery_delay=100,
        ssh_attempt_timeout=90,
        probe_interval=11,
    ),
    ("tcg", "direct"): BootBudget(
        unlock_timeout=2400,
        initial_delivery_delay=120,
        ssh_attempt_timeout=300,
        probe_interval=2,
    ),
    ("tcg", "tor"): BootBudget(
        unlock_timeout=3000,
        initial_delivery_delay=300,
        ssh_attempt_timeout=300,
        probe_interval=11,
    ),
}


def boot_budget(accel: str, transport: str) -> BootBudget:
    key = (accel, transport)
    if key not in _BUDGETS:
        raise ValueError(f"No boot budget for accel={accel!r}, transport={transport!r}")
    return _BUDGETS[key]


def guest_cpus(host_cpus: int | None) -> int:
    if host_cpus is None:
        return 1
    return max(1, min(MAX_GUEST_CPUS, host_cpus))
