"""Type check the Python Lambdas and the shared utils with mypy, one source folder at a time.

Every Lambda's code is a ``handler.py`` in its own ``src/`` folder, so a single
mypy run would see many modules named ``handler``. This runs mypy on each folder
in turn, with the settings in ``mypy.ini`` at the repository root, and fails if
any folder has type errors.

Usage, from the repository root in the virtual environment::

    python src/scripts/type_check.py              # every folder
    python src/scripts/type_check.py ingestion    # folders whose path contains "ingestion"
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SERVICES = REPO / "src" / "services"

# Folders not checked yet, and why; each should come off this list
NOT_CHECKED = {
    "runtimes/strands/src": "the AgentCore container: its pinned packages differ from requirements-dev.txt's, "
                            "so it needs its own environment to check against",
}


def source_folders() -> list[Path]:
    """Every Lambda's src/ folder, and the shared utils', in path order."""
    folders = {p.parent for p in SERVICES.glob("**/src/*.py")
               if "tests" not in p.parts and "cdk.out" not in p.parts}
    return sorted(f for f in folders if f.relative_to(SERVICES).as_posix() not in NOT_CHECKED)


def check(folder: Path) -> bool:
    """Whether mypy finds no errors in the folder; prints what it finds."""
    result = subprocess.run([sys.executable, "-m", "mypy", "--config-file", str(REPO / "mypy.ini"), str(folder)],
                            cwd=REPO, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(result.stdout + result.stderr, end="")
    return result.returncode == 0


def main(argv: list[str]) -> int:
    folders = [f for f in source_folders() if not argv or any(a in f.as_posix() for a in argv)]
    failed = [f.relative_to(REPO) for f in folders if not check(f)]
    if failed:
        print(f"Type errors in {len(failed)} of {len(folders)} folders: " + ", ".join(map(str, failed)))
        return 1
    print(f"No type errors in {len(folders)} folders ({len(NOT_CHECKED)} not checked yet: "
          + ", ".join(NOT_CHECKED) + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
