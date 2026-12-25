from types import SimpleNamespace

import pytest

from lim import catalog
from lim.core.errors import LimError
from lim.image import setup
from lim.image.acquire import cache, choosers, transfer
from lim.image.plan import ImagePlan
from lim.image.security import accounts
from lim.packages import install_packages


@pytest.fixture
def plan():
    return ImagePlan()


class TestDistributionChoosers:
    def test_arch_rpi4_uses_aarch64_and_high_memory_cost(self, plan, answers):
        answers("4")
        choosers.choose_arch(plan)
        assert plan.image_name == "ArchLinuxARM-rpi-aarch64-latest.tar.gz"
        assert plan.luks_memory_cost == "256000"
        assert plan.raspberry_pi_version == "4"
        assert (
            plan.signing_key_fingerprint
            == (catalog.arch_rpi_images()["4"]["signing_key_fingerprint"])
        )
        assert plan.signature_not_before == catalog.arch_rpi_images()["4"]["signature_not_before"]
        assert plan.download_url == (
            "http://os.archlinuxarm.org/os/ArchLinuxARM-rpi-aarch64-latest.tar.gz"
        )

    def test_arch_rpi1_uses_armv7_and_low_memory_cost(self, plan, answers):
        answers("1")
        choosers.choose_arch(plan)
        assert plan.image_name == "ArchLinuxARM-rpi-armv7-latest.tar.gz"
        assert plan.luks_memory_cost == "64000"

    def test_no_place_in_the_list_is_taken_for_a_version(self, plan, answers):
        answers("5", "2")
        choosers.choose_arch(plan)
        assert plan.raspberry_pi_version == "2"

    def test_arch_unknown_version_raises(self, plan):
        with pytest.raises(LimError):
            choosers.apply_arch(plan, "99")

    def test_manjaro_gnome_25(self, plan, answers):
        answers("25")
        choosers.choose_manjaro(plan)
        entry = catalog.manjaro_gnome_releases()["25"]
        assert plan.image_name == entry["image"]
        assert plan.base_download_url == entry["url"]
        assert plan.image_checksum == entry["checksum"]

    def test_manjaro_raspberrypi_release_sets_rpi_version(self, plan, answers):
        answers("raspberrypi")
        choosers.choose_manjaro(plan)
        entry = catalog.manjaro_gnome_releases()["raspberrypi"]
        assert plan.raspberry_pi_version == "4"
        assert plan.luks_memory_cost == "256000"
        assert plan.image_name == entry["image"]
        assert plan.image_checksum == entry["checksum"]

    def test_retropie_rpi3_shares_rpi2_image(self, plan, answers):
        answers("3")
        choosers.choose_retropie(plan)
        assert plan.image_name == catalog.retropie_images()["2"]["image"]
        assert plan.image_checksum == catalog.retropie_images()["2"]["checksum"]
        assert plan.base_download_url == catalog.retropie_images()["2"]["url"]

    def test_raspios_works_with_a_catalog_older_than_its_memory_limit(
        self, plan, answers, monkeypatch
    ):
        entry = dict(catalog.raspios_images()["lite64"])
        del entry["luks_memory_cost"]
        monkeypatch.setattr(catalog, "raspios_images", lambda: {"lite64": entry})
        answers("lite64")
        choosers.choose_raspios(plan)
        assert plan.luks_memory_cost is None

    @pytest.mark.parametrize("unknown", ["gentoo", "0", "99", ""])
    def test_an_answer_outside_the_list_is_asked_again(self, plan, answers, unknown):
        answers(unknown, "raspios", "lite64")
        choosers.choose_linux_image(plan)
        assert plan.distribution == "raspios"

    def test_numeric_selection_maps_to_distribution(self, plan, answers):
        number = str(list(choosers.DISTRIBUTION_CHOOSERS).index("raspios") + 1)
        answers(number, "lite64")
        choosers.choose_linux_image(plan)
        assert plan.distribution == "raspios"

    def test_name_selection_still_works(self, plan, answers):
        answers("arch", "1")
        choosers.choose_linux_image(plan)
        assert plan.distribution == "arch"


class TestImageFlowVerification:
    def test_unverifiable_image_aborts_by_default(self, tmp_path, plan, answers, fake_runner):
        plan.image_folder = tmp_path
        (tmp_path / "local.iso").touch()
        answers("windows", "local.iso", "")
        with pytest.raises(LimError, match="cannot be verified"):
            setup._choose_image(plan)

    @pytest.mark.usefixtures("fake_runner")
    @pytest.mark.parametrize("linux", ["linux", "Linux", "LINUX"])
    def test_linux_in_any_case_leads_to_the_encryption_question(self, plan, answers, linux):
        answers("", linux, "torbox", "y", lambda: pytest.fail("a question after the refusal"))
        with pytest.raises(LimError, match="cannot encrypt torbox"):
            setup._choose_image(plan)

    def test_a_local_image_may_lie_in_the_home_of_the_user(self, home, plan, answers):
        plan.image_folder = home / "Software"
        plan.image_folder.mkdir()
        (home / "local.iso").touch()
        answers("~/local.iso")
        choosers.choose_local_image(plan)
        assert plan.image_path == home / "local.iso"

    def test_confirmed_unverifiable_image_continues(self, tmp_path, plan, answers, fake_runner):
        plan.image_folder = tmp_path
        (tmp_path / "local.iso").touch()
        answers("windows", "", "locale.iso", "local.iso", "y")
        setup._choose_image(plan)
        assert plan.verification_waived is True
        assert plan.image_name == "local.iso"

    @pytest.mark.usefixtures("fake_runner")
    def test_a_local_image_lim_cannot_unpack_is_refused_at_its_question(
        self, tmp_path, plan, answers
    ):
        plan.image_folder = tmp_path
        (tmp_path / "local.rar").touch()
        answers("windows", "local.rar")
        with pytest.raises(LimError, match=r"cannot unpack local\.rar"):
            setup._choose_image(plan)


class TestPartitionInput:
    def test_contains_boot_size_and_writes_table(self):
        script = transfer.arch_partition_input("+500M")
        assert script.startswith("o\n")
        assert "\n+500M\n" in script
        assert script.endswith("w\n")


class TestDecompressCommand:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("image.zip", ["unzip", "-p"]),
            ("image.img.gz", ["gunzip", "-c"]),
            ("image.iso", ["pv"]),
            ("image.img.xz", ["unxz", "-c"]),
        ],
    )
    def test_known_formats(self, tmp_path, name, expected):
        path = tmp_path / name
        command = transfer.decompress_command(path)
        assert command[: len(expected)] == expected
        assert command[-1] == str(path)

    def test_unknown_format_raises(self, tmp_path):
        with pytest.raises(LimError):
            transfer.decompress_command(tmp_path / "image.rar")


class TestInstallPackages:
    def test_pacman_for_arch(self, tmp_path, fake_runner):
        install_packages("arch", tmp_path, "btrfs-progs")
        steps = [cmd[4:] for cmd in fake_runner.commands() if cmd[0] == "chroot"]
        assert steps[-1] == ["pacman", "--noconfirm", "-Sy", "--needed", "btrfs-progs"]

    def test_apt_for_retropie(self, tmp_path, fake_runner):
        install_packages("retropie", tmp_path, "btrfs-progs")
        steps = [cmd[4:] for cmd in fake_runner.commands() if cmd[0] == "chroot"]
        assert steps == [
            ["apt-get", "update"],
            ["DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", "btrfs-progs"],
        ]

    def test_unsupported_distribution_raises(self, tmp_path, fake_runner):
        with pytest.raises(LimError):
            install_packages("gentoo", tmp_path, "btrfs-progs")


class TestConfigureHelpers:
    def test_configure_sudoers(self, tmp_path):
        accounts.configure_sudoers(tmp_path, "administrator")
        sudoers = tmp_path / "etc/sudoers.d/administrator"
        assert sudoers.read_text() == "administrator ALL=(ALL:ALL) ALL\n"
        assert (sudoers.stat().st_mode & 0o777) == 0o440

    def test_configure_ssh_key(self, tmp_path):
        public_key = tmp_path / "id_rsa.pub"
        public_key.write_text("ssh-rsa AAAA test@host\n")
        ssh_folder = tmp_path / "root/home/user/.ssh"
        authorized_keys = ssh_folder / "authorized_keys"
        accounts.configure_ssh_key(str(public_key), tmp_path / "root", ssh_folder, authorized_keys)
        assert authorized_keys.read_text() == "ssh-rsa AAAA test@host\n"
        assert (ssh_folder.stat().st_mode & 0o777) == 0o700
        assert (authorized_keys.stat().st_mode & 0o777) == 0o600

    @pytest.mark.parametrize("planted", [".ssh", ".ssh/authorized_keys"])
    def test_configure_ssh_key_refuses_planted_symlink(self, tmp_path, planted):
        public_key = tmp_path / "id_rsa.pub"
        public_key.write_text("ssh-rsa AAAA test@host\n")
        host_file = tmp_path / "host/sudoers"
        host_file.parent.mkdir()
        host_file.write_text("root ALL=(ALL) ALL\n")
        root = tmp_path / "root"
        link = root / "home/user" / planted
        link.parent.mkdir(parents=True)
        link.symlink_to(host_file if planted.endswith("keys") else host_file.parent)
        ssh_folder = root / "home/user/.ssh"
        with pytest.raises(LimError, match="Refusing to follow the symlink"):
            accounts.configure_ssh_key(
                str(public_key), root, ssh_folder, ssh_folder / "authorized_keys"
            )
        assert host_file.read_text() == "root ALL=(ALL) ALL\n"

    def test_configure_ssh_key_missing_source_raises(self, tmp_path):
        with pytest.raises(LimError):
            accounts.configure_ssh_key(
                str(tmp_path / "missing.pub"),
                tmp_path,
                tmp_path / ".ssh",
                tmp_path / ".ssh/authorized_keys",
            )


class TestImageCache:
    def test_cache_lives_in_the_invoking_sudo_users_home(self, plan, tmp_path, monkeypatch):
        monkeypatch.setenv("SUDO_USER", "kevin")
        monkeypatch.setattr(
            cache.pwd, "getpwnam", lambda name: SimpleNamespace(pw_dir=str(tmp_path / name))
        )
        assert cache.prepare_image_folder(plan) == "kevin"
        assert plan.image_folder == tmp_path / "kevin/Software/Images"
        assert not (tmp_path / "kevin").exists()
