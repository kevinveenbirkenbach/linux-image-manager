import contextlib
import subprocess
import threading
import time
from pathlib import Path

from tests.e2e.qemu import _config
from tests.e2e.qemu._config import QemuSpec

_PROMPT_WAIT = 4
_POLL_INTERVAL = 1


def ssh_log_path(spec: QemuSpec) -> Path:
    return spec.work_dir / "ssh-delivery.log"


class Delivery:
    def __init__(self, spec: QemuSpec, attempt_timeout: int):
        self._boot_over = threading.Event()
        self._thread = threading.Thread(
            target=self._hold_session_open, args=(spec, attempt_timeout), daemon=True
        )
        self._thread.start()

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        self._boot_over.set()
        self._thread.join()

    def _hold_session_open(self, spec: QemuSpec, attempt_timeout: int) -> None:
        with ssh_log_path(spec).open("a") as log_file:
            log_file.write("--- delivery attempt ---\n")
            log_file.flush()
            ssh = subprocess.Popen(
                _config.ssh_argv(spec),
                stdin=subprocess.PIPE,
                stdout=log_file,
                stderr=log_file,
                text=True,
            )
            try:
                if not self._boot_over.wait(_PROMPT_WAIT):
                    with contextlib.suppress(OSError):
                        ssh.stdin.write(spec.passphrase + "\n")
                        ssh.stdin.flush()
                deadline = time.monotonic() + attempt_timeout
                while ssh.poll() is None and time.monotonic() < deadline:
                    if self._boot_over.wait(_POLL_INTERVAL):
                        break
            finally:
                ssh.kill()
                with contextlib.suppress(OSError):
                    ssh.stdin.close()
                ssh.wait()
