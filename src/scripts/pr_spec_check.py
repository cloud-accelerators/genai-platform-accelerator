"""Check that a pull request closing requirement work also updates the spec.

A PR that closes a requirement issue (titled `FR-n: …` or `NFR-n: …`, or
labelled `requirement`) has delivered some of that requirement, so it ticks the
criteria and updates the status in docs/requirements.md in the same change
(CONTRIBUTING.md, "Requirements and issues"). The issue's `no-spec-change`
label says the work changes nothing there.

CI runs this on every pull request, with the PR's description and the files it
changes, and looks up each closed issue with the GitHub CLI:

    python src/scripts/pr_spec_check.py --body-file body.md --changed-files changed.txt
"""

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

SPEC = "docs/requirements.md"
NO_SPEC_CHANGE = "no-spec-change"

_CLOSES = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)\b", re.IGNORECASE)
_REQUIREMENT_TITLE = re.compile(r"^N?FR-\d+\b")


@dataclass
class Issue:
    """What the check needs to know about an issue."""

    number: int
    title: str
    labels: list[str]

    @property
    def is_requirement_work(self) -> bool:
        return bool(_REQUIREMENT_TITLE.match(self.title)) or "requirement" in self.labels


def closed_issues(body: str) -> list[int]:
    """The issue numbers the description closes, in order, each once."""
    return list(dict.fromkeys(int(n) for n in _CLOSES.findall(body)))


def problems(body: str, changed: list[str], lookup: Callable[[int], Issue]) -> list[str]:
    """Each requirement issue the PR closes without changing the spec or a no-spec-change label."""
    if SPEC in changed:
        return []
    found = []
    for number in closed_issues(body):
        issue = lookup(number)
        if issue.is_requirement_work and NO_SPEC_CHANGE not in issue.labels:
            found.append(
                f"#{number} ({issue.title}) is requirement work, but this PR doesn't change {SPEC}: "
                f"tick its criteria and update its status, or label the issue {NO_SPEC_CHANGE}"
            )
    return found


def gh_issue(number: int) -> Issue:
    """Look up an issue with the GitHub CLI."""
    out = subprocess.run(
        ["gh", "issue", "view", str(number), "--json", "title,labels"],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    return Issue(number, data["title"], [label["name"] for label in data["labels"]])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--body-file", type=Path, required=True, help="the PR's description")
    parser.add_argument("--changed-files", type=Path, required=True, help="the files the PR changes, one per line")
    args = parser.parse_args(argv)

    body = args.body_file.read_text()
    changed = args.changed_files.read_text().split()
    found = problems(body, changed, gh_issue)
    for problem in found:
        print(f"✗ {problem}", file=sys.stderr)
    if not found:
        print("✓ Every requirement issue this PR closes has its spec change")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
