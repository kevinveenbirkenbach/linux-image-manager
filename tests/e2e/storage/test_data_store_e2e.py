import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from tests.e2e._dialog import MAIN_PATH, REPO_ROOT, Step
from tests.e2e.storage._dialogue import lim_env, lim_ok

FUSE_TOOLS = ("encfs", "fusermount", "rsync")

pytestmark = [
    pytest.mark.e2e_fuse,
    pytest.mark.skipif(
        not Path("/dev/fuse").exists() or any(shutil.which(tool) is None for tool in FUSE_TOOLS),
        reason=f"needs /dev/fuse and {', '.join(FUSE_TOOLS)}",
    ),
]

THROWAWAY_STORE_PHRASE = "lim-e2e-store-phrase"
PERSONAL_FILES = {
    ".gitconfig": "[user]\n\tname = lim e2e\n",
    ".ssh/id_lim_e2e": "lim e2e private key stand-in\n",
    "Documents/identity/passport.txt": "lim e2e identity document\n",
}
PASSWORD = Step("Password: ", THROWAWAY_STORE_PHRASE)
NEW_STORE_ANSWERS = Step("Running: encfs ", "y\n")


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "checkout"
    shutil.copytree(REPO_ROOT / "lim", root / "lim", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(MAIN_PATH, root / "main.py")
    yield root
    decrypted = root / "decrypted"
    if os.path.ismount(decrypted):
        subprocess.run(["fusermount", "-u", str(decrypted)], check=False)


def _read(base: Path) -> dict[str, str]:
    return {name: (base / name).read_text() for name in PERSONAL_FILES}


def _leaks(encrypted: Path) -> list[str]:
    secrets = [text.encode() for text in PERSONAL_FILES.values()]
    names = {Path(name).name for name in PERSONAL_FILES}
    return [
        str(path)
        for path in encrypted.rglob("*")
        if path.name in names
        or (path.is_file() and any(secret in path.read_bytes() for secret in secrets))
    ]


def test_import_lock_unlock_export_round_trip(checkout, tmp_path):
    home = tmp_path / "home"
    for name, text in PERSONAL_FILES.items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(text)
    env = lim_env(home)
    main_path = checkout / "main.py"
    decrypted = checkout / "decrypted"
    stored_home = Path(f"{decrypted / 'data'}{home}")

    lim_ok(
        main_path=main_path,
        command="import",
        steps=[NEW_STORE_ANSWERS, PASSWORD, PASSWORD],
        env=env,
    )
    assert _read(stored_home) == PERSONAL_FILES

    lim_ok(main_path=main_path, command="lock", steps=[], env=env)
    assert not decrypted.exists()
    assert (checkout / ".encrypted").is_dir()
    assert _leaks(checkout / ".encrypted") == []

    lim_ok(main_path=main_path, command="unlock", steps=[PASSWORD], env=env)
    assert _read(stored_home) == PERSONAL_FILES

    for name in PERSONAL_FILES:
        (home / name).unlink()
    lim_ok(main_path=main_path, command="export", steps=[], env=env)
    assert _read(home) == PERSONAL_FILES
    assert stat.S_IMODE((home / ".ssh").stat().st_mode) == 0o700

    lim_ok(main_path=main_path, command="lock", steps=[], env=env)
    assert not decrypted.exists()
