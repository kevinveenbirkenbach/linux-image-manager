import shutil
from pathlib import Path

from lim.core import fsutil, runner, ui
from lim.core.errors import LimError

HOST_FILE = Path("/etc/resolv.conf")


class BorrowedResolver:
    def __init__(self, root: Path) -> None:
        self._root = root
        self._file = root / "etc/resolv.conf"
        self._own = root.with_name("resolv.conf")
        self._borrowed: bytes | None = None
        fsutil.refuse_symlinks(root, self._file.parent)
        if self._file.is_symlink() or self._file.exists():
            shutil.copy2(self._file, self._own, follow_symlinks=False)

    def borrow(self) -> None:
        copy = ["cp", "--remove-destination", str(HOST_FILE), f"{self._file.parent}/"]
        self._borrowed = HOST_FILE.read_bytes() if HOST_FILE.is_file() else None
        if runner.run(copy, sudo=True, check=False).returncode != 0:
            ui.warning(f"{HOST_FILE} was not copied, so the image may find no network.")

    def _was_set_meanwhile(self) -> bool:
        if self._file.is_symlink() or not self._file.is_file():
            return self._file.is_symlink() or self._file.exists()
        return not (self._borrowed or b"").startswith(self._file.read_bytes())

    def _put_back(self) -> None:
        fsutil.refuse_symlinks(self._root, self._file.parent)
        has_own = self._own.is_symlink() or self._own.exists()
        if not self._was_set_meanwhile() and has_own:
            new = self._file.with_name("resolv.conf.lim")
            new.unlink(missing_ok=True)
            shutil.copy2(self._own, new, follow_symlinks=False)
            new.replace(self._file)
        elif not self._was_set_meanwhile():
            self._file.unlink(missing_ok=True)
        self._own.unlink(missing_ok=True)

    def give_back(self) -> None:
        try:
            self._put_back()
        except (OSError, LimError) as exc:
            ui.warning(f"The image keeps the name servers of this machine in {self._file}: {exc}")
