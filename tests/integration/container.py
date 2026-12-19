import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

DOCKER = shutil.which("docker")
IMAGE = "debian:bookworm"
ENTRY = "tests/integration/fixtures/ssh-target.sh"
STATE_MOUNT = "/srv/lim-it"
SOURCE_MOUNT = "/src"
READY_MARKER = "LIM_IT_READY"
READY_TIMEOUT = 600
POLL_SECONDS = 2
DOCKER_TIMEOUT = 300


@dataclass(frozen=True)
class SshTarget:
    container: str
    port: int
    state: Path
    host_public_key: str

    def serve_listing(self, listing: str) -> None:
        (self.state / "listing").write_text(listing)


def docker(arguments: list[str]) -> str:
    done = subprocess.run(
        [DOCKER, *arguments], capture_output=True, text=True, timeout=DOCKER_TIMEOUT, check=False
    )
    if done.returncode != 0:
        raise RuntimeError(f"docker {arguments[0]} failed: {done.stderr}")
    return done.stdout


def start(repo_root: Path, state: Path, login: str, initrd: str) -> str:
    return docker(
        [
            *("run", "--detach", "--publish", "127.0.0.1::22"),
            *("--volume", f"{state}:{STATE_MOUNT}:ro"),
            *("--volume", f"{repo_root}:{SOURCE_MOUNT}:ro"),
            *(IMAGE, "bash", f"{SOURCE_MOUNT}/{ENTRY}", login, initrd),
        ]
    ).strip()


def published_port(container: str) -> int:
    mapping = docker(["port", container, "22/tcp"]).splitlines()[0]
    return int(mapping.rsplit(":", 1)[1])


def _logs(container: str) -> str:
    done = subprocess.run(
        [DOCKER, "logs", container],
        capture_output=True,
        text=True,
        timeout=DOCKER_TIMEOUT,
        check=False,
    )
    return done.stdout + done.stderr


def _serves_ssh(port: int) -> bool:
    done = subprocess.run(
        ["ssh-keyscan", "-T", str(POLL_SECONDS), "-p", str(port), "127.0.0.1"],
        capture_output=True,
        text=True,
        timeout=DOCKER_TIMEOUT,
        check=False,
    )
    return done.returncode == 0 and bool(done.stdout.strip())


def await_ready(container: str, port: int) -> None:
    deadline = time.monotonic() + READY_TIMEOUT
    while time.monotonic() < deadline:
        if READY_MARKER in _logs(container) and _serves_ssh(port):
            return
        if docker(["inspect", "--format", "{{.State.Running}}", container]).strip() != "true":
            break
        time.sleep(POLL_SECONDS)
    raise RuntimeError(f"The SSH target container never served SSH:\n{_logs(container)}")


def remove(container: str) -> None:
    subprocess.run(
        [DOCKER, "rm", "--force", container],
        capture_output=True,
        timeout=DOCKER_TIMEOUT,
        check=False,
    )
