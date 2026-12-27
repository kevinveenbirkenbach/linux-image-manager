from lim.image.security import hostkeys, remote_unlock


class TestBuildUnlockArgv:
    def test_onion_wraps_torsocks_and_runs_cryptroot_unlock(self, tmp_path):
        key = tmp_path / "id"
        key.touch()
        argv = remote_unlock.build_unlock_argv("abc.onion", str(key), "cryptroot-unlock", "boot.pi")
        assert argv[0] == "torsocks"
        assert "root@abc.onion" in argv
        assert f'IdentityFile="{key}"' in argv
        assert argv[-1] == "cryptroot-unlock"
        assert "-t" in argv

    def test_direct_target_is_plain_ssh(self):
        argv = remote_unlock.build_unlock_argv("192.168.1.5", "", "", "boot.192.168.1.5")
        assert "torsocks" not in argv
        assert argv[-1] == "root@192.168.1.5"
        assert "-t" not in argv
        assert "-i" not in argv
        assert not [part for part in argv if part.startswith("IdentityFile")]

    def test_a_saved_key_that_is_gone_is_named_and_not_handed_to_ssh(self, tmp_path, capsys):
        gone = tmp_path / "gone"
        argv = remote_unlock.build_unlock_argv("10.0.0.9", str(gone), "", "boot.pi")
        assert str(gone) in capsys.readouterr().out
        assert str(gone) not in " ".join(argv)

    def test_host_key_is_checked_against_the_pinned_alias_only(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        argv = remote_unlock.build_unlock_argv("a.onion", "", "", "boot.pi")
        assert {
            "HostKeyAlias=boot.pi",
            f'UserKnownHostsFile="{tmp_path / hostkeys.KNOWN_HOSTS_SUBPATH}"',
            "GlobalKnownHostsFile=/dev/null",
            "StrictHostKeyChecking=yes",
        } <= set(argv[: argv.index("--")])

    def test_recorded_option_shaped_command_never_reaches_ssh_options(self):
        argv = remote_unlock.build_unlock_argv("10.0.0.9", "", "-oProxyCommand=touch x", "boot.pi")
        assert argv[argv.index("--") + 1 :] == ["root@10.0.0.9", "-oProxyCommand=touch x"]
