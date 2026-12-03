"""Tests for the requirements script: reading entries, the summary, the checks and the filters."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requirements  # noqa: E402

ENTRIES = """### FR-1 Single query endpoint

**Priority:** Critical · **Status:** Done · **Area:** runtimes

**Description:** Must answer every use case through one endpoint.

**Acceptance criteria:**

- [x] One endpoint
- [ ] *(Optional)* A second one

**Why:** One front door.

### FR-2 Token budgets

**Priority:** High · **Status:** Partial · **Area:** runtimes

**Description:** Must limit use.

**Acceptance criteria:**

- [x] Checked first
- [ ] **(Medium)** A hard cap

**Why:** Bills.

### FR-50 Point-in-time recovery

**Status:** Merged · **Area:** infra

**Description:** Merged into NFR-1.

## 6. Non-functional requirements

### NFR-1 Least privilege

**Priority:** Critical · **Status:** Not started · **Area:** security

**Description:** Must give each component only what it uses.

**Acceptance criteria:**

- [ ] Scoped roles

**Why:** Blast radius.
"""


def _spec(tmp_path: Path, entries: str = ENTRIES) -> Path:
    text = f"# Spec\n\n## 4. Summary\n\n{requirements.SUMMARY_START}\nold\n{requirements.SUMMARY_END}\n\n## 5. Functional\n\n{entries}"
    spec = tmp_path / "requirements.md"
    spec.write_text(text)
    return spec


def test_reads_every_entry_with_its_criteria():
    reqs = requirements.parse(ENTRIES)
    assert [r.id for r in reqs] == ["FR-1", "FR-2", "FR-50", "NFR-1"]
    assert reqs[1].priority == "High" and reqs[1].area == "runtimes"
    assert [(c.met, c.text) for c in reqs[1].criteria] == [(True, "Checked first"), (False, "**(Medium)** A hard cap")]
    assert reqs[2].priority is None and reqs[2].criteria == []


def test_anchor_matches_githubs_heading_links():
    req = requirements.Requirement("FR", 78, "Semantic cache beyond ~5,000 entries", "Partial", "runtimes", "Medium")
    assert req.anchor == "fr-78-semantic-cache-beyond-5000-entries"


def test_an_unticked_optional_criterion_doesnt_stop_done():
    assert requirements.problems(requirements.parse(ENTRIES)) == []


def test_a_status_the_criteria_dont_support_is_a_problem():
    wrong = ENTRIES.replace("**Status:** Partial", "**Status:** Done").replace("**Status:** Not started", "**Status:** Partial")
    found = requirements.problems(requirements.parse(wrong))
    assert "FR-2: Done, but 1 criteria aren't ticked" in found
    assert "NFR-1: Partial needs some criteria ticked and some not" in found


def test_unknown_values_and_repeated_ids_are_problems():
    wrong = ENTRIES.replace("**Area:** infra", "**Area:** plumbing") + ENTRIES.split("### FR-2")[0]
    found = requirements.problems(requirements.parse(wrong))
    assert "FR-50: unknown area 'plumbing'" in found
    assert "FR-1: appears more than once" in found


def test_a_checklist_without_its_label_is_a_problem():
    wrong = ENTRIES.replace("Must limit use.\n\n**Acceptance criteria:**\n\n", "Must limit use.\n\n")
    found = requirements.problems(requirements.parse(wrong))
    assert found == ["FR-2: its checklist needs the **Acceptance criteria:** label above it"]


def test_an_entry_without_its_description_label_is_a_problem():
    wrong = ENTRIES.replace("**Description:** Merged into", "Merged into")
    found = requirements.problems(requirements.parse(wrong))
    assert found == ["FR-50: needs a **Description:** paragraph after its status line"]


def test_summary_has_a_table_for_each_kind():
    text = requirements.summary(requirements.parse(ENTRIES))
    functional, non_functional = text.split("### Non-functional requirements")
    assert functional.startswith("### Functional requirements\n\n| ID |")
    assert "FR&#8209;50" in functional and "NFR" not in functional
    assert "NFR&#8209;1" in non_functional and "| [FR" not in non_functional


def test_check_fails_until_the_summary_is_written(tmp_path, capsys):
    spec = _spec(tmp_path)
    assert requirements.main(["--check", "--spec", str(spec)]) == 1
    assert "summary doesn't match" in capsys.readouterr().err
    assert requirements.main(["--write", "--spec", str(spec)]) == 0
    assert requirements.main(["--check", "--spec", str(spec)]) == 0
    assert "| [FR&#8209;50](#fr-50-point-in-time-recovery) | Point-in-time recovery | infra | — | Merged |" in spec.read_text()


def test_an_entry_without_its_status_line_is_an_error(tmp_path, capsys):
    spec = _spec(tmp_path, ENTRIES.replace("**Priority:** High · **Status:** Partial · **Area:** runtimes", "High, Partial"))
    assert requirements.main(["--check", "--spec", str(spec)]) == 1
    assert "FR-2: the line after its heading" in capsys.readouterr().err


def test_filters_by_status_area_and_priority_ignoring_case(tmp_path, capsys):
    spec = _spec(tmp_path)
    requirements.main(["--status", "partial", "--area", "RUNTIMES", "--spec", str(spec)])
    assert capsys.readouterr().out.split() == ["FR-2", "Partial", "High", "runtimes", "Token", "budgets"]


def test_gaps_lists_the_unticked_criteria(tmp_path, capsys):
    spec = _spec(tmp_path)
    requirements.main(["--gaps", "--area", "security", "--spec", str(spec)])
    assert capsys.readouterr().out.strip() == "NFR-1   Scoped roles"


def test_an_id_without_an_entry_is_a_problem():
    reqs = requirements.parse(ENTRIES)
    found = requirements.unknown_references({"ADR-001.md": "See FR-1, NFR-1 and FR-7; not XFR-9 or FR-1a."}, reqs)
    assert found == ["ADR-001.md: mentions FR-7, which has no entry"]


def test_the_next_free_number_must_be_unused():
    reqs = requirements.parse(ENTRIES)
    assert requirements.unknown_references({"spec": "the next free number is FR-51."}, reqs) == []
    assert requirements.unknown_references({"spec": "the next free number is FR-50."}, reqs) == [
        "spec: the next free number is FR-50, but FR-50 is taken"]


def test_check_reads_the_adrs_next_to_the_spec(tmp_path, capsys):
    spec = _spec(tmp_path)
    requirements.main(["--write", "--spec", str(spec)])
    adrs = tmp_path / "architecture" / "adr"
    adrs.mkdir(parents=True)
    (adrs / "ADR-001-x.md").write_text("Delivers FR-99.")
    assert requirements.main(["--check", "--spec", str(spec)]) == 1
    assert "ADR-001-x.md: mentions FR-99, which has no entry" in capsys.readouterr().err
