import os
from pathlib import Path

from tests.e2e._dialog import Outcome, Step, run_lim

LIM_TIMEOUT_SECONDS = 300


def lim_env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "PYTHONUNBUFFERED": "1",
    }


def lim_ok(
    *,
    main_path: Path,
    command: str,
    steps: list[Step],
    env: dict[str, str],
) -> Outcome:
    outcome = run_lim(
        ["--type", command, "--auto-confirm"],
        main_path=main_path,
        steps=steps,
        env=env,
        timeout=LIM_TIMEOUT_SECONDS,
    )
    assert outcome.returncode == 0, f"lim --type {command} failed:\n{outcome.output}"
    return outcome
