import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / ".github/scripts/apt-install.sh"
FETCHED = ["update", "install -y --download-only tor ncat"]
INSTALLED = [*FETCHED, "install -y tor ncat"]
AZURE = "http://azure.archive.ubuntu.com/ubuntu/\tpriority:1"
AWS = "http://us-east-2.ec2.archive.ubuntu.com/ubuntu/\tpriority:1"
NEXT = "https://archive.ubuntu.com/ubuntu/\tpriority:2"
PROGRAMS = {
    "sudo": 'exec "$@"',
    "timeout": 'shift 2; exec /usr/bin/timeout 2 "$@"',
    "sed": 'exec /usr/bin/sed "$1" "$2" "$MIRRORS"',
    "apt-get": 'echo "$*" >>"$LOG"; read -r used <"$MIRRORS"\n'
    'case "$1 $used" in "$BROKEN "*"$BAD"*) $FAULT ;; esac',
}


@pytest.fixture
def install(tmp_path):
    log, mirrors = tmp_path / "log", tmp_path / "mirrors"

    def run(first: str, **fault: str) -> tuple[int, list[str], list[str]]:
        for name, text in PROGRAMS.items():
            program = tmp_path / name
            program.write_text(f"#!/bin/sh\n{text}\n")
            program.chmod(0o755)
        if first:
            mirrors.write_text(f"{first}\n{NEXT}\n")
        path = f"{tmp_path}:{os.environ['PATH']}"
        env = {**os.environ, **fault, "PATH": path, "LOG": str(log), "MIRRORS": str(mirrors)}
        done = subprocess.run(["bash", str(SCRIPT), "tor", "ncat"], env=env, check=False)
        left = mirrors.read_text().splitlines() if first else []
        return done.returncode, log.read_text().splitlines(), left

    return run


def test_a_working_mirror_is_kept(install):
    done = install(AZURE, BROKEN="nothing", BAD="priority:1", FAULT="exit 100")
    assert done == (0, INSTALLED, [AZURE, NEXT])


@pytest.mark.parametrize(
    ("first", "broken", "fault", "tried"),
    [
        (AZURE, "update", "exit 100", FETCHED[:1]),
        (AWS, "install", "exit 100", FETCHED),
        (AZURE, "update", "sleep 8", FETCHED[:1]),
        (AZURE, "install", "sleep 8", FETCHED),
    ],
)
def test_a_mirror_that_fails_or_hangs_is_left_for_the_next(install, first, broken, fault, tried):
    done = install(first, BROKEN=broken, BAD="priority:1", FAULT=fault)
    assert done == (0, [*tried, *INSTALLED], [NEXT])


def test_nothing_is_installed_when_no_mirror_delivers(install):
    code, calls, _mirrors = install(AZURE, BROKEN="update", BAD="priority:", FAULT="exit 100")
    assert code != 0
    assert calls == ["update", "update"]


def test_a_machine_without_a_list_of_mirrors_still_tries_once_more(install):
    code, calls, _mirrors = install("", BROKEN="update", BAD="", FAULT="exit 100")
    assert code != 0
    assert calls == ["update", "update"]
