import json
from dataclasses import dataclass

from lim.image.security import hostkeys, unlock
from tests.e2e._dialog import Step
from tests.e2e.fixtures import account
from tests.e2e.image import _answers
from tests.e2e.image.guided import _leftovers

PUBLIC_KEY = "ssh-ed25519 AAAA-stand-in-public-key lim-e2e\n"


@dataclass(frozen=True)
class Order:
    operator: str
    target: str
    arguments: list[str]
    env: dict[str, str]
    timeout: float


def run_guided(order: Order, steps: list[Step]) -> str:
    with _leftovers.ended(order.target):
        outcome = account.run_lim_as(
            order.operator,
            order.arguments,
            steps=steps,
            env=order.env,
            timeout=order.timeout,
        )
        assert outcome.returncode == 0, outcome.output
        assert _leftovers.mounts(order.target) == [], outcome.output
        assert _leftovers.mappings(order.target) == [], outcome.output
    return outcome.output


def saved_record(operator: str) -> dict:
    records = unlock.records_dir(account.HOME_BASE / operator)
    return json.loads((records / f"{_answers.HOSTNAME}.json").read_text())


def assert_unlock_target_saved(operator: str, luks_uuid: str) -> None:
    assert saved_record(operator)["luks_uuid"] == luks_uuid
    alias = hostkeys.host_key_alias(_answers.HOSTNAME)
    assert hostkeys.is_pinned(hostkeys.known_hosts_path(account.HOME_BASE / operator), alias)
