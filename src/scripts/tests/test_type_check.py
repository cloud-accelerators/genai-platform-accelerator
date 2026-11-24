"""Tests for the type check script: which folders it checks, and when it fails."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import type_check  # noqa: E402


def _names() -> set[str]:
    return {f.relative_to(type_check.SERVICES).as_posix() for f in type_check.source_folders()}


def test_checks_every_lambda_and_the_shared_utils():
    names = _names()
    assert {"shared/src", "runtime-router/src", "runtimes/simple-rag/src",
            "use-cases/research-assistant/src"} <= names
    assert all(name.endswith("/src") for name in names)


def test_leaves_out_tests_and_the_folders_not_checked_yet():
    names = _names()
    assert not any("tests" in name for name in names)
    assert not names & set(type_check.NOT_CHECKED)


def test_fails_when_any_folder_has_errors(monkeypatch, capsys):
    monkeypatch.setattr(type_check, "check", lambda folder: folder.parent.name != "sessions")
    assert type_check.main([]) == 1
    assert "src/services/sessions/src" in capsys.readouterr().out


def test_passes_and_names_the_folders_not_checked(monkeypatch, capsys):
    monkeypatch.setattr(type_check, "check", lambda folder: True)
    assert type_check.main(["sessions"]) == 0
    assert "No type errors in 1 folders" in capsys.readouterr().out
