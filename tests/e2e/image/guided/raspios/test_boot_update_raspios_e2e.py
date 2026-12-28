import pytest

from lim.image.initramfs import old_keys
from lim.image.security import hostkeys
from tests.e2e.image import _answers, _prerequisites
from tests.e2e.image.guided import _guided_build, _opened_disk
from tests.e2e.image.guided.raspios import _boot_side as boot_side
from tests.e2e.image.guided.raspios import _tree as tree
from tests.e2e.image.source import _raspios as raspios

pytestmark = [pytest.mark.e2e_root, _prerequisites.root_tools(), _prerequisites.raspberry_chroot()]

NEW_KEY = "ssh-ed25519 AAAA-second-unlock-key lim-e2e-new\n"
KEYS_FILE = "etc/dropbear/initramfs/authorized_keys"
RESOLVER = "etc/resolv.conf"
OWN_RESOLVER = "nameserver 192.0.2.53\n"
CHANGED_SINCE = (
    "etc/initramfs-tools/hooks/tor",
    "etc/initramfs-tools/scripts/init-premount/tor",
    "etc/tor/initramfs-torrc",
)
PRIVATE_SINCE = {
    "etc/fstab": ",fmask=0177,dmask=0077",
    "etc/initramfs-tools/initramfs.conf": "UMASK=0077\n",
}
ADDED_SINCE = "etc/initramfs-tools/scripts/init-bottom/tor"
NOTED = {"root/etc/lim", f"root/{old_keys.NOTED}"}


@pytest.fixture
def new_key(built):
    return built.bench.public_key("new", NEW_KEY)


@pytest.fixture
def unpinned(built):
    path = hostkeys.known_hosts_path(built.bench.home)
    pinned = path.read_text()
    alias = hostkeys.system_host_key_alias(_answers.HOSTNAME)
    kept = [line for line in pinned.splitlines(keepends=True) if not line.startswith(f"{alias} ")]
    path.write_text("".join(kept))
    yield alias
    path.write_text(pinned)


def _images(opened):
    return [boot_side.initramfs_of(opened, kernel) for kernel in raspios.KERNELS]


def _leave_as_an_older_lim_did(opened):
    for name in CHANGED_SINCE:
        path = opened.root / name
        path.write_text(f"{path.read_text()}\n")
    (opened.root / ADDED_SINCE).unlink()
    kept = [word for word in opened.kernel_arguments() if not word.startswith("tor_ntp=")]
    (opened.boot / "cmdline.txt").write_text(f"{' '.join(kept)}\n")
    (opened.root / RESOLVER).write_text(OWN_RESOLVER)
    for name, private in PRIVATE_SINCE.items():
        path = opened.root / name
        text = path.read_text()
        assert text.count(private) == 1
        path.write_text(text.replace(private, ""))
    for image in _images(opened):
        image.chmod(0o644)


def _rebuilt(name):
    return name.startswith(("boot/initrd.img-", "initramfs")) or name == raspios.BUILD_LOG


def _snapshot(device, workdir):
    with _opened_disk.opened(device, workdir) as opened:
        return {"boot": tree.entries(opened.boot), "root": tree.entries(opened.root)}


def _changes(before, after):
    return {
        f"{part}/{name}"
        for part in before
        for name in {*before[part], *after[part]}
        if before[part].get(name) != after[part].get(name) and not _rebuilt(name)
    }


def _initramfs(device, workdir):
    with _opened_disk.opened(device, workdir / "disk") as opened:
        return {
            kernel: tree.initramfs_entries(boot_side.initramfs_of(opened, kernel), workdir / kernel)
            for kernel in raspios.KERNELS
        }


def test_a_new_key_arrives_once_and_a_second_run_changes_nothing(
    built, disk_copy, new_key, unpinned, tmp_path
):
    flags = ["--authorized-key", str(new_key)]
    assert unpinned not in boot_side.trust_of(built.bench.home).pins
    fresh = _snapshot(disk_copy, tmp_path)
    with _opened_disk.opened_for_writing(disk_copy, tmp_path) as opened:
        _leave_as_an_older_lim_did(opened)

    first = built.bench.boot_update(disk_copy, flags)
    assert first.returncode == 0, first.output
    after = _snapshot(disk_copy, tmp_path)
    assert _changes(fresh, after) == {f"root/{KEYS_FILE}", f"root/{RESOLVER}", *NOTED}
    trust = boot_side.trust_of(built.bench.home)
    boot_side.assert_saved_files_belong_to(built.bench.operator, built.bench.home)
    with _opened_disk.opened(disk_copy, tmp_path) as updated:
        system_keys = {(updated.root / f"{key}.pub").read_text() for key in raspios.STOCK_KEYS}
        assert {boot_side.public_part(key) for key in system_keys} == trust.pins[unpinned]
        assert (updated.root / KEYS_FILE).read_text() == _guided_build.PUBLIC_KEY + NEW_KEY
        assert (updated.root / RESOLVER).read_text() == OWN_RESOLVER
        assert [image.stat().st_mode & 0o777 for image in _images(updated)] == [0o600, 0o600]
        for kernel in raspios.KERNELS:
            initramfs = boot_side.unpacked(updated, kernel, tmp_path)
            assert boot_side.authorized_keys(initramfs) == _guided_build.PUBLIC_KEY + NEW_KEY
            boot_side.assert_opens_the_disk(initramfs, kernel, updated)
            boot_side.assert_answers_as(initramfs, trust)
            boot_side.assert_started_by_the_firmware(updated, kernel)
    contents = _initramfs(disk_copy, tmp_path / "first")

    second = built.bench.boot_update(disk_copy, flags)
    assert second.returncode == 0, second.output
    assert _changes(after, _snapshot(disk_copy, tmp_path)) == set()
    assert _initramfs(disk_copy, tmp_path / "second") == contents
    assert boot_side.trust_of(built.bench.home) == trust


def test_a_failed_run_brings_every_old_file_back(built, disk_copy, new_key, tmp_path):
    with _opened_disk.opened_for_writing(disk_copy, tmp_path) as opened:
        _leave_as_an_older_lim_did(opened)
        raspios.add_failing_hook(opened.root, 0o755)
        builds = (opened.root / raspios.BUILD_LOG).read_text()
    before = _snapshot(disk_copy, tmp_path)

    outcome = built.bench.boot_update(disk_copy, ["--authorized-key", str(new_key)])

    assert outcome.returncode == 1, outcome.output
    assert f"{raspios.FAILING_HOOK} failed with return 1" in outcome.output
    with _opened_disk.opened(disk_copy, tmp_path) as restored:
        assert (
            restored.root / raspios.BUILD_LOG
        ).read_text() == f"{builds}{raspios.KERNEL_WITH_INITRAMFS}\n"
    after = _snapshot(disk_copy, tmp_path)
    del before["root"][raspios.BUILD_LOG], after["root"][raspios.BUILD_LOG]
    assert after == before
