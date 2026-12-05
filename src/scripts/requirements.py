"""The requirements in docs/requirements.md: filter them, write their summary, and check it.

Each requirement is an entry: a `### FR-n Name` heading, a line with its
priority, status and area, a **Description:** of the requirement, its
acceptance criteria as a checklist under an **Acceptance criteria:** label,
and why it's needed. The
summary near the top lists them all, one line each, in a table of functional
requirements and one of non-functional ones. It's written from the entries,
never edited by hand.

List requirements, filtered by any mix of status, area and priority:

    python src/scripts/requirements.py --status Partial --area security

List the unticked criteria of those requirements instead:

    python src/scripts/requirements.py --gaps --area runtimes

After editing an entry, write the summary again:

    python src/scripts/requirements.py --write

Check that the summary matches the entries, that each status agrees with
its criteria, and that every requirement ID the spec and the ADRs mention has
an entry (the verification gate runs this):

    python src/scripts/requirements.py --check
"""

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

SPEC = Path(__file__).resolve().parents[2] / "docs" / "requirements.md"

STATUSES = ("Done", "Partial", "Not started", "Merged")
PRIORITIES = ("Critical", "High", "Medium", "Low")
AREAS = ("runtimes", "knowledge", "quality", "security", "infra", "observability", "frontends", "development")

SUMMARY_START = "<!-- summary:start: written by src/scripts/requirements.py --write; edit the entries below instead -->"
SUMMARY_END = "<!-- summary:end -->"

_HEADING = re.compile(r"^### (N?FR)-(\d+) (.+)$")
_META = re.compile(r"^(?:\*\*Priority:\*\* (\w+) · )?\*\*Status:\*\* ([\w ]+?) · \*\*Area:\*\* (\w+)$")
_CRITERION = re.compile(r"^- \[([ x])\] (.*)$")
CRITERIA_LABEL = "**Acceptance criteria:**"
DESCRIPTION_LABEL = "**Description:** "
_REFERENCE = re.compile(r"(?<![\w-])(N?FR)-(\d+)\b")
_NEXT_FREE = re.compile(r"the next free number is FR-(\d+)")


@dataclass
class Criterion:
    """One acceptance criterion and whether it's met."""

    met: bool
    text: str

    @property
    def optional(self) -> bool:
        return self.text.startswith("*(Optional)*")


@dataclass
class Requirement:
    """One requirement entry."""

    kind: str
    number: int
    name: str
    status: str
    area: str
    priority: str | None
    criteria: list[Criterion] = field(default_factory=list)
    labelled: bool = False
    described: bool = False

    @property
    def id(self) -> str:
        return f"{self.kind}-{self.number}"

    @property
    def anchor(self) -> str:
        """The heading's anchor, worked out as GitHub does."""
        text = re.sub(r"[^\w\- ]", "", f"{self.id} {self.name}".lower())
        return text.replace(" ", "-")


class SpecError(Exception):
    """An entry in the spec can't be read."""


def parse(text: str) -> list[Requirement]:
    """Every requirement entry in the spec's text, in the order they appear."""
    found: list[Requirement] = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        heading = _HEADING.match(line)
        if not heading:
            continue
        meta = _META.match(lines[i + 2]) if i + 2 < len(lines) else None
        if not meta:
            raise SpecError(f"{heading[1]}-{heading[2]}: the line after its heading must give its priority, status and area")
        priority, status, area = meta[1], meta[2], meta[3]
        req = Requirement(heading[1], int(heading[2]), heading[3], status, area, priority)
        req.described = i + 4 < len(lines) and lines[i + 4].startswith(DESCRIPTION_LABEL)
        for rest in lines[i + 3:]:
            if rest.startswith("### ") or rest.startswith("## "):
                break
            if rest == CRITERIA_LABEL and not req.criteria:
                req.labelled = True
            criterion = _CRITERION.match(rest)
            if criterion:
                req.criteria.append(Criterion(criterion[1] == "x", criterion[2]))
        found.append(req)
    return found


def problems(reqs: list[Requirement]) -> list[str]:
    """What's wrong with the entries: unknown values, repeated IDs, or a status the criteria don't support."""
    found: list[str] = []
    seen: set[str] = set()
    for r in reqs:
        if r.id in seen:
            found.append(f"{r.id}: appears more than once")
        seen.add(r.id)
        if r.status not in STATUSES:
            found.append(f"{r.id}: unknown status {r.status!r}")
        if r.area not in AREAS:
            found.append(f"{r.id}: unknown area {r.area!r}")
        if not r.described:
            found.append(f"{r.id}: needs a {DESCRIPTION_LABEL.strip()} paragraph after its status line")
        if r.status == "Merged":
            continue
        if r.criteria and not r.labelled:
            found.append(f"{r.id}: its checklist needs the {CRITERIA_LABEL} label above it")
        if r.priority not in PRIORITIES:
            found.append(f"{r.id}: unknown priority {r.priority!r}")
        met = [c for c in r.criteria if c.met]
        gaps = [c for c in r.criteria if not c.met and not c.optional]
        if r.status == "Done" and gaps:
            found.append(f"{r.id}: Done, but {len(gaps)} criteria aren't ticked")
        if r.status == "Not started" and met:
            found.append(f"{r.id}: Not started, but {len(met)} criteria are ticked")
        if r.status == "Partial" and not (met and gaps):
            found.append(f"{r.id}: Partial needs some criteria ticked and some not")
    return found


def unknown_references(texts: dict[str, str], reqs: list[Requirement]) -> list[str]:
    """IDs the texts mention that have no entry, and a next free number that's already taken.

    `texts` maps a file's name to its text. The spec's next free number is the
    one ID it may mention without an entry.
    """
    known = {r.id for r in reqs}
    found: list[str] = []
    for name, text in texts.items():
        next_free = _NEXT_FREE.search(text)
        if next_free:
            taken = max((r.number for r in reqs if r.kind == "FR"), default=0)
            if int(next_free[1]) <= taken:
                found.append(f"{name}: the next free number is FR-{next_free[1]}, but FR-{taken} is taken")
            text = text.replace(next_free[0], "")
        unknown = sorted({f"{m[1]}-{m[2]}" for m in _REFERENCE.finditer(text)} - known)
        found.extend(f"{name}: mentions {rid}, which has no entry" for rid in unknown)
    return found


SUMMARY_TABLES = (("FR", "Functional requirements"), ("NFR", "Non-functional requirements"))


def summary(reqs: list[Requirement]) -> str:
    """The summary: a table of functional requirements, then one of non-functional ones, one line for each."""
    parts: list[str] = []
    for kind, title in SUMMARY_TABLES:
        rows = [f"### {title}", "", "| ID | Feature | Area | Priority | Status |", "|---|---|---|---|---|"]
        for r in sorted((r for r in reqs if r.kind == kind), key=lambda r: r.number):
            rid = r.id.replace("-", "&#8209;")
            rows.append(f"| [{rid}](#{r.anchor}) | {r.name} | {r.area} | {r.priority or '—'} | {r.status.replace(' ', '&nbsp;')} |")
        parts.append("\n".join(rows))
    return "\n\n".join(parts)


def with_summary(text: str, reqs: list[Requirement]) -> str:
    """The spec's text with its summary written from the entries."""
    start, end = text.find(SUMMARY_START), text.find(SUMMARY_END)
    if start < 0 or end < start:
        raise SpecError("the summary's start and end markers are missing")
    return text[:start] + SUMMARY_START + "\n" + summary(reqs) + "\n" + text[end:]


def matching(reqs: list[Requirement], status: str | None, area: str | None, priority: str | None) -> list[Requirement]:
    """The requirements with the given status, area and priority, ignoring case; None matches any."""
    def same(value: str | None, wanted: str | None) -> bool:
        return wanted is None or (value or "").lower() == wanted.lower()
    return [r for r in reqs if same(r.status, status) and same(r.area, area) and same(r.priority, priority)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--status", help="Done, Partial, Not started or Merged")
    parser.add_argument("--area", help=", ".join(AREAS))
    parser.add_argument("--priority", help=", ".join(PRIORITIES))
    parser.add_argument("--gaps", action="store_true", help="list the unticked criteria instead")
    parser.add_argument("--write", action="store_true", help="write the summary from the entries")
    parser.add_argument("--check", action="store_true", help="check the entries and that the summary matches them")
    parser.add_argument("--spec", type=Path, default=SPEC, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    text = args.spec.read_text()
    try:
        reqs = parse(text)
        if args.write:
            args.spec.write_text(with_summary(text, reqs))
            print(f"Wrote the summary of {len(reqs)} requirements")
            return 0
        if args.check:
            found = problems(reqs)
            texts = {args.spec.name: text}
            for adr in sorted((args.spec.parent / "architecture" / "adr").glob("*.md")):
                texts[adr.name] = adr.read_text()
            found += unknown_references(texts, reqs)
            if with_summary(text, reqs) != text:
                found.append("the summary doesn't match the entries: run python src/scripts/requirements.py --write")
            for problem in found:
                print(f"✗ {problem}", file=sys.stderr)
            if not found:
                print(f"✓ {len(reqs)} requirements, summary up to date")
            return 1 if found else 0
    except SpecError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    for r in matching(reqs, args.status, args.area, args.priority):
        if args.gaps:
            for c in r.criteria:
                if not c.met:
                    print(f"{r.id:7} {c.text}")
        else:
            print(f"{r.id:7} {r.status:12} {r.priority or '—':9} {r.area:14} {r.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
