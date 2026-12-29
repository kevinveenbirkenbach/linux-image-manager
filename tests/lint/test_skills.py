import re
from pathlib import Path

import yaml

from lim import cli

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / "skills"
LIM_COMMAND = re.compile(r"lim --type\s+([a-z0-9-]+)")
README_COMMAND_ROW = re.compile(r"^\| `([a-z][a-z0-9-]*)` +\|", re.MULTILINE)
YAML_PARSING = re.compile(r"import yaml|yaml\.safe_load|yaml\.load|\byq\b")
SKILL_REFERENCE = re.compile(r"`(lim-[a-z0-9-]+)` skill")


def _skill_files() -> list[Path]:
    return sorted(path for path in SKILLS.rglob("*") if path.is_file())


def test_every_skill_names_only_existing_lim_commands():
    unknown = {
        f"{path.relative_to(REPO_ROOT)}: {command}"
        for path in _skill_files()
        for command in LIM_COMMAND.findall(path.read_text())
        if command not in cli.COMMANDS
    }
    assert not unknown, f"Skills name lim commands that lim/cli.py lacks: {sorted(unknown)}"


def test_every_skill_calls_only_existing_skills():
    missing = {
        f"{path.relative_to(REPO_ROOT)}: {name}"
        for path in _skill_files()
        for name in SKILL_REFERENCE.findall(path.read_text())
        if not (SKILLS / name / "SKILL.md").is_file()
    }
    assert not missing, f"Skills call skills that skills/ lacks: {sorted(missing)}"


def test_no_skill_parses_yaml():
    parsing = [
        str(path.relative_to(REPO_ROOT))
        for path in _skill_files()
        if YAML_PARSING.search(path.read_text())
    ]
    assert not parsing, f"Skills must read lim --type profiles, not YAML: {parsing}"


def test_every_skill_front_matter_names_itself_and_describes_itself():
    skills = sorted(SKILLS.glob("*/SKILL.md"))
    assert skills
    for path in skills:
        front_matter = yaml.safe_load(path.read_text().split("---")[1])
        assert front_matter["name"] == path.parent.name, path
        assert front_matter["description"], path


def test_the_readme_table_lists_exactly_the_commands_of_lim():
    documented = README_COMMAND_ROW.findall((REPO_ROOT / "README.md").read_text())
    assert sorted(documented) == sorted(cli.COMMANDS)
