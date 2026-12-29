from pathlib import Path

PUBLIC_KEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGxpbS1zdGFuZC1pbi1rZXktZm9yLWl0cy10ZXN0cy0w lim-e2e\n"
)
SECOND_KEY = (
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGxpbS1zZWNvbmQta2V5LWZvci1pdHMtdGVzdHMtMDAw lim-e2e-new\n"
)
PUBLIC_KEYS = Path(__file__).parent / "fixtures/public-keys"
