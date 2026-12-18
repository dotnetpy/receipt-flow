"""Fail if any term from ``.private-terms`` appears in git-tracked files.

The term list is gitignored and local: it holds company names, hosts, chat IDs and
other identifiers that must never reach the public repository. Matching is
case-insensitive. Lines starting with ``#`` and blank lines are ignored.
"""

import argparse
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

TERMS_FILE = Path(".private-terms")


def load_terms(path: Path) -> list[str]:
    """Read forbidden terms, skipping comments and blank lines.

    Args:
        path: The terms file.

    Returns:
        Lower-cased terms; empty if the file does not exist.
    """
    if not path.exists():
        return []
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line.lower() for line in lines if line and not line.startswith("#")]


def tracked_files() -> list[Path]:
    """List files tracked (or staged) by git in the current repository."""
    result = subprocess.run(
        ["git", "ls-files", "-z"],  # noqa: S607 - git resolved from PATH on purpose
        check=True,
        capture_output=True,
    )
    return [Path(name) for name in result.stdout.decode().split("\0") if name]


def find_violations(files: Iterable[Path], terms: Sequence[str]) -> list[tuple[Path, str]]:
    """Return (file, term) pairs for every forbidden term found.

    Args:
        files: Files to scan; unreadable or binary files are scanned as lossy text.
        terms: Lower-cased forbidden terms.

    Returns:
        Violations. The term itself is reported only as its length to avoid
        echoing sensitive values into CI logs.
    """
    violations: list[tuple[Path, str]] = []
    for file in files:
        if not file.is_file() or file == TERMS_FILE:
            continue
        content = file.read_bytes().decode("utf-8", errors="ignore").lower()
        name = str(file).lower()
        violations.extend(
            (file, f"<term of {len(term)} chars>")
            for term in terms
            if term in content or term in name
        )
    return violations


def main(argv: Sequence[str] | None = None) -> int:
    """Scan the given files (or all tracked files) and report violations."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args(argv)

    terms = load_terms(TERMS_FILE)
    if not terms:
        return 0
    violations = find_violations(args.files or tracked_files(), terms)
    for file, term in violations:
        print(f"forbidden term {term} found in {file}", file=sys.stderr)
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
