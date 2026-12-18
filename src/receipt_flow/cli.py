"""Command-line entry point (``receipt-flow``)."""

import argparse
import logging
import os
import sys
from collections.abc import Sequence
from typing import TextIO

from dotenv import dotenv_values

from receipt_flow import __version__
from receipt_flow.errors import ReceiptFlowError


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser.

    Returns:
        The configured parser.
    """
    parser = argparse.ArgumentParser(prog="receipt-flow", description=__doc__)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command")
    run = commands.add_parser("run", help="process pending messages once")
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="run end to end over in-memory fakes and synthetic data (no external calls)",
    )
    rehearse = commands.add_parser(
        "rehearse",
        help="read-only run over the real invoices group: no Odoo writes, no replies",
    )
    rehearse.add_argument(
        "--live-test",
        action="store_true",
        help="TEST only: create drafts in the TEST Odoo and send notices to Telegram",
    )
    return parser


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    """Run the CLI.

    Args:
        argv: Arguments without the program name; defaults to ``sys.argv[1:]``.
        out: Where to print results; defaults to ``sys.stdout``.

    Returns:
        Process exit code.
    """
    out = out or sys.stdout
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "rehearse":
        logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
        return _rehearse(out, live=args.live_test)
    if args.command != "run":
        parser.print_help(out)
        return 0
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if args.dry_run:
        return _dry_run(out)
    return _real_run(out)


def _dry_run(out: TextIO) -> int:
    from receipt_flow.demo import run_demo  # noqa: PLC0415 - keep CLI startup light

    result = run_demo()
    summary = result.summary
    print("== Dry run (fakes + synthetic data) ==", file=out)
    print(
        f"groups={summary.groups} posted={summary.posted} errors={summary.errors} "
        f"ignored={summary.ignored} deferred={summary.deferred} by_source={summary.by_source}",
        file=out,
    )
    print("\n-- Draft bills --", file=out)
    for bill_id, bill in result.accounting.bills.items():
        total = sum((line.amount for line in bill.lines), start=0)
        print(f"#{bill_id} {bill.reference} {bill.invoice_date} base={total}", file=out)
    print("\n-- Bot messages --", file=out)
    for sent in result.messenger.sent:
        target = f"reply to {sent.reply_to}" if sent.reply_to else f"chat {sent.chat_id}"
        label = sent.filename or sent.text.replace("\n", " | ")
        print(f"[{target}] {label}", file=out)
    return 0


def _real_run(out: TextIO) -> int:
    from receipt_flow.bootstrap import build_processor, http_client  # noqa: PLC0415
    from receipt_flow.config import Settings  # noqa: PLC0415

    try:
        with http_client() as client:
            summary = build_processor(Settings(), client).run()
    except ReceiptFlowError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(f"run {summary.run_id}: posted={summary.posted} errors={summary.errors}", file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def _rehearse(out: TextIO, *, live: bool = False) -> int:
    from receipt_flow.bootstrap import http_client  # noqa: PLC0415
    from receipt_flow.config import Settings  # noqa: PLC0415
    from receipt_flow.rehearsal import live_test, rehearse  # noqa: PLC0415

    try:
        with http_client() as client:
            if live:
                prod_url = os.environ.get("ODOO_PROD_URL") or dotenv_values(".env").get(
                    "ODOO_PROD_URL"
                )
                live_test(Settings(), client, out, prod_url=prod_url)
                return 0
            return rehearse(Settings(), client, out)
    except ReceiptFlowError as err:
        print(f"error: {err}", file=out)
        return 1
