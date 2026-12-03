"""Tests for the PR spec check: closing requirement work needs a change to the spec."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pr_spec_check  # noqa: E402
from pr_spec_check import Issue  # noqa: E402

ISSUES = {
    1: Issue(1, "FR-42: run the gate in CI on every pull request", []),
    2: Issue(2, "Fix a typo in the README", ["documentation"]),
    3: Issue(3, "NFR-16: tidy the audit allowlist", ["no-spec-change"]),
    4: Issue(4, "Untitled requirement work", ["requirement"]),
}


def check(body: str, changed: list[str]) -> list[str]:
    return pr_spec_check.problems(body, changed, ISSUES.__getitem__)


def test_reads_every_closing_keyword_once():
    body = "Closes #1, fixes #2 and Resolves #4. Also closed #1. Mentions #3 without closing it."
    assert pr_spec_check.closed_issues(body) == [1, 2, 4]


def test_requirement_work_needs_the_spec_changed():
    found = check("Closes #1", ["src/infra/lib/config.ts"])
    assert len(found) == 1 and found[0].startswith("#1 (FR-42: run the gate")


def test_a_requirement_label_counts_without_an_id_in_the_title():
    assert len(check("Closes #4", [])) == 1


def test_passes_when_the_spec_changes():
    assert check("Closes #1\nCloses #4", ["docs/requirements.md", "src/x.py"]) == []


def test_passes_for_other_issues_and_no_spec_change_labels():
    assert check("Closes #2\nCloses #3", ["README.md"]) == []
    assert check("No issue: a typo", ["README.md"]) == []


def test_main_reads_the_body_and_changed_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pr_spec_check, "gh_issue", ISSUES.__getitem__)
    body, changed = tmp_path / "body.md", tmp_path / "changed.txt"
    body.write_text("## What changed\n\nCloses #1\n")
    changed.write_text("src/infra/lib/config.ts\n")
    assert pr_spec_check.main(["--body-file", str(body), "--changed-files", str(changed)]) == 1
    assert "label the issue no-spec-change" in capsys.readouterr().err
    changed.write_text("docs/requirements.md\n")
    assert pr_spec_check.main(["--body-file", str(body), "--changed-files", str(changed)]) == 0
