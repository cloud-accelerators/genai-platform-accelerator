"""Tests for the pre-push hook: its stale-copy warning, and its copy in CONTRIBUTING.md."""

import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HOOK = REPO / "src" / "scripts" / "hooks" / "pre-push"


def run_installed_hook(tmp_path: Path, installed: str) -> subprocess.CompletedProcess:
    """Run an installed copy of the hook from a repo root holding the current hook.

    With nothing on stdin there are no refs to push, so the hook takes the
    docs-only path and exits without running the gate.
    """
    (tmp_path / "src" / "scripts" / "hooks").mkdir(parents=True)
    shutil.copy(HOOK, tmp_path / "src" / "scripts" / "hooks" / "pre-push")
    hooks = tmp_path / ".git" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "pre-push").write_text(installed)
    return subprocess.run(["bash", ".git/hooks/pre-push"], cwd=tmp_path, input="",
                          capture_output=True, text=True, check=False)


def test_warns_when_the_installed_hook_is_out_of_date(tmp_path):
    outdated = HOOK.read_text().replace("Running pre-push verification gate", "Running an older gate")
    result = run_installed_hook(tmp_path, outdated)
    assert result.returncode == 0
    assert "differs from src/scripts/hooks/pre-push" in result.stderr
    assert "cp src/scripts/hooks/pre-push .git/hooks/pre-push" in result.stderr


def test_says_nothing_when_the_installed_hook_is_current(tmp_path):
    result = run_installed_hook(tmp_path, HOOK.read_text())
    assert result.returncode == 0
    assert result.stderr == ""
    assert "skipping the verification gate" in result.stdout


def test_contributing_shows_the_current_hook():
    contributing = (REPO / "CONTRIBUTING.md").read_text()
    marker = "Contents of `src/scripts/hooks/pre-push`:\n\n```bash\n"
    start = contributing.index(marker) + len(marker)
    shown = contributing[start:contributing.index("```", start)]
    assert shown == HOOK.read_text(), "CONTRIBUTING.md's copy of the pre-push hook is out of date"
