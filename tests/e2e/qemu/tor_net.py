import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

BOOTSTRAP_TIMEOUT = 180
BOOTSTRAP_ATTEMPTS = 2
_GUEST_HOST_ALIAS = "10.0.2.2"
_LOG_TAIL_LINES = 8


def _failure_of(attempt: Callable[[], None]) -> str | None:
    try:
        attempt()
    except RuntimeError as error:
        return str(error)
    return None


def bootstrap_with_retry(
    attempt: Callable[[], None],
    reset: Callable[[], None],
    attempts: int,
) -> None:
    failures: list[str] = []
    for number in range(1, attempts + 1):
        failure = _failure_of(attempt)
        if failure is None:
            return
        failures.append(f"attempt {number}/{attempts}: {failure}")
        reset()
    raise RuntimeError(
        "The host Tor client never bootstrapped to the public Tor network. This is a "
        "network failure on the test host, not a lim unlock failure.\n" + "\n".join(failures)
    )


class PublicTorClient:
    def __init__(self, work_dir: Path, socks_port: int) -> None:
        self.socks_port = socks_port
        self.test_network_conf: Path | None = None
        self.control_socket: Path | None = None
        self._control: tempfile.TemporaryDirectory | None = None
        self._work_dir = work_dir
        self._log = work_dir / "tor-client.log"
        self._data = work_dir / "tor-client-data"
        self._process: subprocess.Popen | None = None

    def start(self) -> None:
        bootstrap_with_retry(self._launch, self._reset, BOOTSTRAP_ATTEMPTS)

    def _reset(self) -> None:
        self.stop()
        self._log.unlink(missing_ok=True)

    def _launch(self) -> None:
        self._data.mkdir(parents=True, exist_ok=True)
        self._data.chmod(0o700)
        empty_torrc = self._work_dir / "tor-client-torrc"
        empty_torrc.write_text("")
        self._control = tempfile.TemporaryDirectory(prefix="lim-tor-")
        self.control_socket = Path(self._control.name) / "control"
        self._process = subprocess.Popen(
            [
                "tor",
                "-f",
                str(empty_torrc),
                "--SocksPort",
                str(self.socks_port),
                "--ControlSocket",
                str(self.control_socket),
                "--DataDirectory",
                str(self._data),
                "--Log",
                f"notice file {self._log}",
                "--Log",
                f"[rend]info file {self._work_dir / 'tor-client-hs.log'}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_for_bootstrap(self._log, self._process)

    def stop(self) -> None:
        if self._process is None:
            return
        self._process.terminate()
        try:
            self._process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait(timeout=5)
        self._process = None
        self._control.cleanup()


class ChutneyNetwork:
    def __init__(self, chutney_path: Path, work_dir: Path, network: str) -> None:
        self._chutney = chutney_path
        self._network = network
        self._work_dir = work_dir
        self.socks_port = 0
        self.control_socket: Path | None = None
        self.test_network_conf: Path | None = None

    def _run(self, *args: str) -> None:
        subprocess.run(
            [str(self._chutney / "chutney"), *args, self._network],
            cwd=self._chutney,
            check=True,
        )

    def start(self) -> None:
        self._run("configure")
        self._run("start")
        self._run("wait_for_bootstrap")
        client_torrc = _find_client_torrc(self._chutney / "net" / "nodes")
        self.socks_port = _parse_socks_port(client_torrc)
        self.test_network_conf = self._emit_network_conf(client_torrc)

    def _emit_network_conf(self, client_torrc: Path) -> Path:
        wanted = ("TestingTorNetwork", "DirAuthority", "DirServer", "AlternateDirAuthority")
        lines = [
            line.replace("127.0.0.1", _GUEST_HOST_ALIAS)
            for line in client_torrc.read_text().splitlines()
            if line.strip().startswith(wanted)
        ]
        conf = self._work_dir / "tor-test-network.conf"
        conf.write_text("\n".join(lines) + "\n")
        return conf

    def stop(self) -> None:
        self._run("stop")


def wait_for_bootstrap(log_path: Path, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + BOOTSTRAP_TIMEOUT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"tor exited early (code {process.returncode}).\n{_log_tail(log_path)}"
            )
        if log_path.is_file() and "Bootstrapped 100%" in log_path.read_text():
            return
        time.sleep(1)
    raise RuntimeError(f"tor client did not bootstrap in time.\n{_log_tail(log_path)}")


def _log_tail(log_path: Path) -> str:
    if not log_path.is_file():
        return "(no tor log written)"
    tail = log_path.read_text().splitlines()[-_LOG_TAIL_LINES:]
    return "tor log:\n  " + "\n  ".join(tail)


def _find_client_torrc(nodes_dir: Path) -> Path:
    for torrc in sorted(nodes_dir.glob("*/torrc")):
        if _parse_socks_port(torrc):
            return torrc
    raise RuntimeError(f"No chutney client with a SocksPort under {nodes_dir}.")


def _parse_socks_port(torrc: Path) -> int:
    if not torrc.is_file():
        return 0
    for line in torrc.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "SocksPort" and parts[1].isdigit():
            port = int(parts[1])
            if port:
                return port
    return 0
