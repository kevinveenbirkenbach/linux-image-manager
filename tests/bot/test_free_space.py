import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / ".github/scripts/free-space.sh"
GIGABYTE = 10**9


@pytest.mark.parametrize(("above", "code"), [(-1, 0), (1, 1)], ids=["enough", "too little"])
def test_the_build_starts_only_with_enough_free_space(tmp_path, above, code):
    needed = shutil.disk_usage(tmp_path).free // GIGABYTE + above
    command = ["bash", str(SCRIPT), str(tmp_path), str(needed)]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    assert done.returncode == code
    assert f"{tmp_path} has " in done.stdout
    assert f"needs {needed} GB" in done.stdout
