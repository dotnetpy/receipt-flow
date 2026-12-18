"""Command-line entry point (``receipt-flow``)."""

import argparse
import sys
from collections.abc import Sequence

from receipt_flow import __version__


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser.

    Returns:
        The configured parser. Subcommands (e.g. ``run --dry-run``) arrive in Phase 2.
    """
    parser = argparse.ArgumentParser(prog="receipt-flow", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.

    Returns:
        Process exit code.
    """
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help(sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
