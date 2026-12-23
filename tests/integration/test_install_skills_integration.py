import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_every_run_links_every_skill_even_when_the_paths_hold_a_space(tmp_path):
    checkout, home = tmp_path / "check out", tmp_path / "home dir"
    checkout.mkdir()
    (checkout / "skills").symlink_to(REPO_ROOT / "skills")
    skills = {path.name for path in (REPO_ROOT / "skills").iterdir()}
    install = ["make", "-C", str(checkout), "-f", str(REPO_ROOT / "Makefile"), "install-skills"]
    for _run in range(2):
        subprocess.run([*install, f"HOME={home}"], check=True, capture_output=True, timeout=30)
        for skill_home in (home / ".agents/skills", home / ".claude/skills"):
            links = list(skill_home.iterdir())
            assert {link.name for link in links} == skills
            assert all(link.is_symlink() and (link / "SKILL.md").is_file() for link in links)
