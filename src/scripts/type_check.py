"""Type check the Python Lambdas, the shared utils and the developer scripts with mypy, one folder at a time.

Every Lambda's code is a ``handler.py`` in its own ``src/`` folder, so a single
mypy run would see many modules named ``handler``. This runs mypy on each folder
in turn, with the settings in ``mypy.ini`` at the repository root, and fails if
any folder has type errors. Unit tests aren't checked.

The Strands container is checked against its own pinned packages, which
``requirements-dev.txt`` installs as constraints.

Usage, from the repository root in the virtual environment::

    python src/scripts/type_check.py              # every folder
    python src/scripts/type_check.py ingestion    # folders whose path contains "ingestion"
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SERVICES = REPO / "src" / "services"
SCRIPTS = REPO / "src" / "scripts"


def source_folders() -> list[Path]:
    """Every Lambda's src/ folder, the shared utils' and the scripts', in path order."""
    folders = {p.parent for p in SERVICES.glob("**/src/*.py")
               if "tests" not in p.parts and "cdk.out" not in p.parts}
    return sorted(folders) + [SCRIPTS]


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
    print(f"No type errors in {len(folders)} folders")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
