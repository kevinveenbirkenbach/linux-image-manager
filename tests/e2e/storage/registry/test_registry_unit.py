import itertools
import multiprocessing
import os
import shutil
import signal
import sys

import pytest

from tests.e2e.storage.registry import _registry

FOLLOWED = {_registry.__file__, shutil.__file__}
TABLE = "data UUID=1 /etc/luks-keys/data.keyfile luks\n"
KEYS = {"data.keyfile": b"key of the data disk", "backup.keyfile": b"key of the backup disk"}


@pytest.fixture
def registry(tmp_path):
    crypttab, fstab, keys = (tmp_path / name for name in ("crypttab", "fstab", "luks-keys"))
    crypttab.write_text(TABLE)
    crypttab.chmod(0o640)
    keys.mkdir(mode=0o700)
    for name, content in KEYS.items():
        (keys / name).write_bytes(content)
    return crypttab, fstab, keys


def _as_a_test_changes_it(crypttab, fstab, keys):
    crypttab.write_text("only the line of a test disk\n")
    fstab.write_text("a new table\n")
    (keys / "test.keyfile").write_bytes(b"key of a test disk")


def _run(paths):
    with _registry.kept(paths, allowed=True):
        _as_a_test_changes_it(*paths)


def _killed_at(paths, line):
    left = itertools.count(line - 1, -1)

    def follow(frame, event, _arg):
        if frame.f_code.co_filename not in FOLLOWED:
            return None
        if event == "line" and next(left) == 0:
            os.kill(os.getpid(), signal.SIGKILL)
        return follow

    def child():
        sys.settrace(follow)
        _run(paths)

    process = multiprocessing.get_context("fork").Process(target=child)
    process.start()
    process.join()
    return process.exitcode == -signal.SIGKILL


def _refusal_of(paths):
    with pytest.raises(pytest.fail.Exception) as refused:
        _run(paths)
    return str(refused.value)


def _content(folder):
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_a_run_puts_everything_back_and_leaves_nothing_behind(registry, tmp_path):
    crypttab, fstab, keys = registry
    _run(registry)
    assert crypttab.read_text() == TABLE
    assert crypttab.stat().st_mode & 0o777 == 0o640
    assert not fstab.exists()
    assert _content(keys) == KEYS
    assert keys.stat().st_mode & 0o777 == 0o700
    assert sorted(path.name for path in tmp_path.iterdir()) == ["crypttab", "luks-keys"]


def test_a_run_that_is_killed_at_any_moment_keeps_the_key_files(tmp_path, registry):
    crypttab, _fstab, keys = registry
    original = shutil.copytree(tmp_path, tmp_path.with_name(f"{tmp_path.name}-original"))
    for line in itertools.count(1):
        if not _killed_at(registry, line):
            break
        assert _content(keys).items() >= KEYS.items(), f"killed at line {line}"
        assert crypttab.exists()
        saved = _registry.beside(crypttab, "saved")
        assert TABLE in {path.read_text() for path in (crypttab, saved) if path.exists()}
        copies = [path for path in tmp_path.iterdir() if "lim-e2e" in path.name]
        refusal = _refusal_of(registry) if copies else ""
        assert [path for path in copies if str(path) not in refusal] == [], f"line {line}"
        shutil.rmtree(tmp_path)
        shutil.copytree(original, tmp_path)
    assert line > len(KEYS)


def test_the_tests_refuse_to_start_on_a_computer_with_key_files(registry):
    crypttab, _fstab, keys = registry
    with (
        pytest.raises(pytest.fail.Exception, match=f"{keys} already holds key files"),
        _registry.kept(registry, allowed=False),
    ):
        _as_a_test_changes_it(*registry)
    assert crypttab.read_text() == TABLE
    assert _content(keys) == KEYS


def test_an_empty_key_folder_needs_no_permission(registry):
    crypttab, _fstab, keys = registry
    for path in keys.iterdir():
        path.unlink()
    with _registry.kept(registry, allowed=False):
        _as_a_test_changes_it(*registry)
    assert crypttab.read_text() == TABLE
    assert _content(keys) == {}


def test_the_next_run_names_what_a_killed_one_left(registry):
    crypttab = registry[0]
    context = _registry.kept(registry, allowed=True)
    context.__enter__()
    _as_a_test_changes_it(*registry)
    saved = _registry.beside(crypttab, "saved")
    with pytest.raises(pytest.fail.Exception, match=str(saved)):
        _run(registry)
    assert saved.read_text() == TABLE
