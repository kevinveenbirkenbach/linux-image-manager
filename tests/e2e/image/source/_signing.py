import shutil
import subprocess
import tempfile
from pathlib import Path

UNATTENDED = ("--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase", "")


class GpgHome:
    def __init__(self, prefix: str) -> None:
        self.path = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))

    def gpg(self, arguments: list[str]) -> bytes:
        return subprocess.run(
            ["gpg", "--homedir", str(self.path), *UNATTENDED, *arguments],
            capture_output=True,
            check=True,
        ).stdout

    def close(self) -> None:
        subprocess.run(
            ["gpgconf", "--homedir", str(self.path), "--kill", "all"],
            capture_output=True,
            check=False,
        )
        shutil.rmtree(self.path, ignore_errors=True)


def lim_home() -> GpgHome:
    home = GpgHome("lim-gpg-")
    (home.path / "dirmngr.conf").write_text("no-use-tor\n")
    return home


class SigningKey:
    def __init__(self, home: GpgHome, uid: str) -> None:
        self.home = home
        home.gpg(["--quick-gen-key", uid, "ed25519", "sign", "1d"])
        listing = home.gpg(["--with-colons", "--fingerprint", uid]).decode()
        self.fingerprint = next(
            line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr:")
        )

    def sign(self, artifact: Path, signature: Path) -> None:
        self.home.gpg(
            [
                "--local-user",
                self.fingerprint,
                "--output",
                str(signature),
                "--detach-sign",
                str(artifact),
            ]
        )

    def armored(self) -> bytes:
        return self.home.gpg(["--armor", "--export", self.fingerprint])
