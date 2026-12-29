import pytest

from lim.core import device as device_module
from lim.core.device import PluggedDisk
from lim.core.errors import LimError
from lim.image import raspberry
from lim.image.acquire import questions, retroflag
from lim.image.plan import ImagePlan, SystemAnswers
from lim.image.security.tang.options import NO_TANG
from lim.image.session import ImageSession
from tests._keys import PUBLIC_KEY

CARD = PluggedDisk("mmcblk0", "plugged")


@pytest.fixture
def session(tmp_path):
    session = ImageSession(CARD)
    session.root_mount_path = tmp_path
    return session


class TestStateOfTheDisk:
    @pytest.fixture
    def written_image(self, monkeypatch):
        def configured(*_steps) -> None:
            raise LimError("a later step failed")

        monkeypatch.setattr(raspberry, "_seed_boot_uuid", lambda _session: None)
        monkeypatch.setattr(raspberry, "_configure_users_and_keys", configured)
        return ImagePlan(distribution="arch")

    def _configure(self, plan, session):
        with pytest.raises(LimError):
            raspberry.configure_raspberry_image(plan, session, None, NO_TANG)

    def test_a_disk_that_never_opened_is_unchanged(self, written_image, session, monkeypatch):
        def refuse(_session) -> None:
            raise LimError("wrong passphrase")

        monkeypatch.setattr(raspberry, "_ensure_image_mounted", refuse)
        self._configure(written_image, session)
        assert device_module.unfinished() == {}

    def test_a_mounted_disk_counts_as_changed(self, written_image, session, monkeypatch):
        monkeypatch.setattr(raspberry, "_ensure_image_mounted", lambda _session: None)
        self._configure(written_image, session)
        assert device_module.unfinished() == {"/dev/mmcblk0": device_module.CHANGED}

    @pytest.mark.usefixtures("fake_runner")
    def test_an_erased_disk_stays_erased(self, written_image, session, monkeypatch):
        monkeypatch.setattr(raspberry, "_ensure_image_mounted", lambda _session: None)
        device_module.start_writing(CARD, device_module.ERASED)
        self._configure(written_image, session)
        assert device_module.unfinished() == {"/dev/mmcblk0": device_module.ERASED}


class TestFinishedArchDisk:
    @pytest.fixture
    def finished(self, session, tmp_path, fake_runner):
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc/mkinitcpio.conf").write_text("HOOKS=(base tor dropbear encryptssh)\n")
        (tmp_path / "etc/fstab").write_text("/dev/mmcblk0p1 /boot vfat defaults 0 0\n")
        session.boot_mount_path = tmp_path / "boot"
        fake_runner.outputs["-s TYPE"] = "crypto_LUKS"
        fake_runner.outputs["-s UUID"] = "disk-a"
        return session

    @staticmethod
    def _files(root):
        return {path: path.read_text() for path in root.rglob("*") if path.is_file()}

    def test_it_is_refused_as_soon_as_its_root_is_mounted(self, finished, tmp_path, fake_runner):
        before = self._files(tmp_path)
        plan = ImagePlan(distribution="arch", raspberry_pi_version="4", encrypt_system=True)
        with pytest.raises(LimError, match="lim --type boot-update"):
            raspberry.configure_raspberry_image(plan, finished, None, NO_TANG)
        assert self._files(tmp_path) == before
        changes = [cmd[0] for method, cmd, _ in fake_runner.calls if method == "run"]
        assert changes == ["cryptsetup", "mount", "mount"]
        assert device_module.unfinished() == {}


class TestHostname:
    @pytest.mark.parametrize(
        ("typed", "expected"), [(["My Pi!", "../x", "my-pi"], "my-pi"), ([""], "alarm")]
    )
    def test_only_a_valid_hostname_reaches_the_image(self, tmp_path, answers, typed, expected):
        (tmp_path / "etc").mkdir()
        (tmp_path / "etc/hostname").write_text("alarm\n")
        answers(*typed)
        hostname = questions.ask_hostname("Hostname", required=False)
        raspberry._configure_hostname(tmp_path, hostname)
        assert (tmp_path / "etc/hostname").read_text() == f"{expected}\n"


DOOR = "front door"
YES = {"rename_user": True, "sudo_rights": True, "update": True, "retroflag": True}
NO = dict.fromkeys(YES, False)


class TestEveryAnswer:
    @pytest.fixture
    def configure(self, session, tmp_path, monkeypatch, fake_runner):
        for folder in ("home/pi", "etc/ssh", "boot"):
            (tmp_path / folder).mkdir(parents=True)
        (tmp_path / "etc/hostname").write_text("retropie\n")
        (tmp_path / "etc/ssh/sshd_config").touch()
        (tmp_path / "id.pub").write_text(PUBLIC_KEY)
        session.boot_mount_path = tmp_path / "boot"
        fake_runner.success_by_fragment["/usr/bin/env"] = True
        installed = []
        monkeypatch.setattr(raspberry, "_ensure_image_mounted", lambda _session: None)
        monkeypatch.setattr(raspberry, "_seed_boot_uuid", lambda _session: None)
        monkeypatch.setattr(retroflag, "install_shutdown_script", installed.append)

        def run(answers: SystemAnswers) -> list:
            plan = ImagePlan(distribution="retropie")
            raspberry.configure_raspberry_image(plan, session, answers, NO_TANG)
            return installed

        return run

    @pytest.mark.usefixtures("answers")
    def test_each_yes_reaches_the_system_without_a_question(self, configure, tmp_path, fake_runner):
        key, hostname = str(tmp_path / "id.pub"), "my-pi"
        said = SystemAnswers(public_key_path=key, password=DOOR, hostname=hostname, **YES)
        assert len(configure(said)) == 1
        assert (tmp_path / "etc/hostname").read_text() == "my-pi\n"
        assert (tmp_path / "etc/sudoers.d/administrator").is_file()
        assert (tmp_path / "home/administrator/.ssh/authorized_keys").is_file()
        assert fake_runner.find("useradd", "administrator")
        assert fake_runner.find("apt-get", "upgrade")
        [typed] = [text for _, cmd, text in fake_runner.calls if cmd[-1] == "chpasswd"]
        assert typed == f"administrator:{DOOR}\nroot:{DOOR}\n"
        assert len(fake_runner.find("/bin/bash", "-s", "--")) == 1

    @pytest.mark.usefixtures("answers")
    def test_each_no_leaves_the_system_as_it_is(self, configure, tmp_path, fake_runner):
        said = SystemAnswers(public_key_path="", password="", hostname="", **NO)
        assert configure(said) == []
        assert (tmp_path / "etc/hostname").read_text() == "retropie\n"
        assert not (tmp_path / "etc/sudoers.d").exists()
        assert sorted(path.name for path in (tmp_path / "home/pi").iterdir()) == []
        for program in ("useradd", "upgrade", "chpasswd"):
            assert fake_runner.find(program) == []
        assert fake_runner.find("/bin/bash", "-s", "--") == []


@pytest.mark.parametrize(
    ("written", "key", "typed"),
    [
        (True, "id.pub", [""]),
        (True, "", ["", DOOR, DOOR]),
        (False, "", [""]),
    ],
    ids=["a key lets the passwords stay", "a new image wants one", "a kept system keeps its own"],
)
def test_a_new_image_needs_a_key_or_a_password(tmp_path, answers, written, key, typed):
    (tmp_path / "id.pub").write_text(PUBLIC_KEY)
    path = str(tmp_path / key) if key else ""
    answers(path, "n", "n", *typed, "", "n")
    said = raspberry.ask_about_the_system(ImagePlan(distribution="arch"), written=written)
    assert (said.public_key_path, said.password) == (path, typed[-1])
