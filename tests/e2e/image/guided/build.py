import json
from dataclasses import dataclass
from pathlib import Path

from lim.image.security import hostkeys, unlock
from tests.e2e.fixtures import account
from tests.e2e.image import answers
from tests.e2e.image.guided import leftovers

PUBLIC_KEY = "ssh-ed25519 AAAA-stand-in-public-key lim-e2e\n"


@dataclass(frozen=True)
class Order:
    operator: str
    target: str
    arguments: list[str]
    env: dict[str, str]
    timeout: float


def run_guided(order: Order, public_key: Path) -> str:
    with leftovers.ended(order.target):
        outcome = account.run_lim_as(
            order.operator,
            order.arguments,
            steps=answers.guided_arch_build(order.target, str(public_key)),
            env=order.env,
            timeout=order.timeout,
        )
        assert outcome.returncode == 0, outcome.output
        assert leftovers.mounts(order.target) == [], outcome.output
        assert leftovers.mappings(order.target) == [], outcome.output
    return outcome.output


def assert_unlock_target_saved(operator: str, luks_uuid: str) -> None:
    home = account.HOME_BASE / operator
    record = json.loads((unlock.records_dir(home) / f"{answers.HOSTNAME}.json").read_text())
    assert record["luks_uuid"] == luks_uuid
    alias = hostkeys.host_key_alias(answers.HOSTNAME)
    assert hostkeys.is_pinned(hostkeys.known_hosts_path(home), alias)
