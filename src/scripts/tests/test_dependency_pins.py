"""Tests that dependencies are pinned: Python packages to exact versions, GitHub Actions to commits.

A pin installs the same code on every build, so a deploy never picks up a new
release that nobody has reviewed; Dependabot opens PRs to move the pins on.
"""

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]
DEV = REPO / "requirements-dev.txt"
STRANDS = REPO / "src" / "services" / "runtimes" / "strands" / "requirements.txt"
SERVICE_FILES = sorted((REPO / "src" / "services").glob("**/requirements.txt"))

_PINNED = re.compile(r"^[A-Za-z0-9._-]+(\[[A-Za-z0-9,._-]+\])?==[A-Za-z0-9.+!-]+$")
_NAME = re.compile(r"^[A-Za-z0-9._-]+")


def requirements(path: Path) -> list[str]:
    """The file's requirement lines, without comments, blank lines or options such as -c."""
    lines = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("-")]


def name(requirement: str) -> str:
    match = _NAME.match(requirement)
    assert match, requirement
    return match[0].lower().replace("_", "-")


def test_finds_the_service_requirements_files():
    assert STRANDS in SERVICE_FILES
    assert len(SERVICE_FILES) > 1


@pytest.mark.parametrize("path", SERVICE_FILES, ids=lambda p: str(p.relative_to(REPO)))
def test_every_service_requirement_has_an_exact_version(path):
    loose = [r for r in requirements(path) if not _PINNED.match(r)]
    assert loose == [], f"{path.relative_to(REPO)}: pin these with == to an exact version"


def test_every_dev_requirement_has_an_exact_version_or_takes_the_strands_one():
    strands = {name(r) for r in requirements(STRANDS)}
    loose = [r for r in requirements(DEV) if not _PINNED.match(r) and name(r) not in strands]
    assert loose == [], "requirements-dev.txt: pin these with == to an exact version"


def test_a_range_isnt_an_exact_pin():
    assert not _PINNED.match("pypdf>=4.0.0")
    assert not _PINNED.match("pypdf")
    assert _PINNED.match("PyJWT[crypto]==2.15.1")


def test_dependabot_updates_every_lambdas_requirements():
    """Each Lambda's requirements.txt is in dependabot.yml; the Strands container's is generated, so it isn't."""
    config = yaml.safe_load((REPO / ".github" / "dependabot.yml").read_text())
    listed = {d for u in config["updates"] if u["package-ecosystem"] == "pip" for d in u.get("directories", [])}
    wanted = {"/" + str(p.parent.relative_to(REPO)) for p in SERVICE_FILES if p != STRANDS}
    assert listed == wanted



def dependabot_updates() -> list[dict]:
    return yaml.safe_load((REPO / ".github" / "dependabot.yml").read_text())["updates"]


def test_dependabot_leaves_major_versions_to_a_pr_of_their_own():
    """A major version usually needs code changes, so it never joins a grouped PR; actions are the exception."""
    major = {"dependency-name": "*", "update-types": ["version-update:semver-major"]}
    missing = [u["package-ecosystem"] + " " + u.get("directory", "(Lambdas)") for u in dependabot_updates()
               if u["package-ecosystem"] != "github-actions" and major not in u.get("ignore", [])]
    assert missing == []


def test_dependabot_leaves_the_strands_container_alone():
    """requirements-dev.txt reads the container's file as a constraint; it's regenerated in the base image instead."""
    dev = next(u for u in dependabot_updates() if u["package-ecosystem"] == "pip" and u.get("directory") == "/")
    assert str(STRANDS.relative_to(REPO)) in dev.get("exclude-paths", [])
    lambdas = next(u for u in dependabot_updates() if "directories" in u)
    assert {"dependency-name": "strands-agents"} in lambdas.get("ignore", [])

def test_every_action_is_pinned_to_a_commit():
    """A tag can be moved to other code; a commit SHA can't. Dependabot updates the SHA and its version comment."""
    uses = [line.split("uses:", 1)[1].strip()
            for workflow in (REPO / ".github" / "workflows").glob("*.yml")
            for line in workflow.read_text().splitlines() if line.strip().startswith(("uses:", "- uses:"))]
    assert uses
    loose = [u for u in uses if not re.match(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40} # v\d", u)]
    assert loose == [], "pin these to a full commit SHA, with the version as a comment"
