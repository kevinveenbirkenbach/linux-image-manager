from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib", reason="Python 3.10 reads no TOML")

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_an_installed_lim_has_every_file_it_reads():
    declared = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    package = REPO_ROOT / "lim"
    patterns = declared["tool"]["setuptools"]["package-data"]["lim"]
    shipped = {path for pattern in patterns for path in package.glob(pattern)}
    left_out = [
        str(path.relative_to(REPO_ROOT))
        for path in sorted(package.rglob("*"))
        if path.is_file() and path.suffix not in {".py", ".pyc"} and path not in shipped
    ]
    assert not left_out, f"pyproject.toml ships no such file: {left_out}"
