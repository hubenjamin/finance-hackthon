"""Demo runner: feeds each fixture invoice to the ADK agent in one fresh Session."""
from __future__ import annotations

import argparse
import asyncio
import time
from decimal import Decimal
from pathlib import Path
from typing import Awaitable, Callable

from safe_payments.agent import build_agent
from safe_payments.audit import AuditLog
from safe_payments.extraction import labelled_invoice_numbers
from safe_payments.metrics import (InvoiceMetrics, Usage, format_report, project, summarize,
                                   to_json, usage_from_events)
from safe_payments.session import Session

APP_NAME = "safe_payments"
USER_ID = "demo"
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = ROOT / "data"
DEFAULT_AUDIT = ROOT / "demo_audit.jsonl"
DEFAULT_LIMIT = 5  # the demo story; --all runs every invoice
DEFAULT_SHOW_PACE = 0.4  # seconds between steps in --show mode, so a recording is readable


def prompt_approver(invoice, decision) -> bool:
    """Show every fact the human approves, repr()-escaped so values cannot spoof
    the prompt with newlines or terminal control codes."""
    print("\nApproval requested")
    print(f"  vendor:         {invoice.vendor_name!r}")
    print(f"  invoice number: {invoice.invoice_number!r}")
    print(f"  amount:         {str(invoice.amount)!r}")
    print(f"  currency:       {invoice.currency!r}")
    print(f"  bank account:   {invoice.bank_account!r}")
    print("  policy reasons:")
    for r in decision.results:
        print(f"    - {r.rule!r}: {r.reason!r}")
    return input("Approve payment? [y/N] ").strip().lower() in ("y", "yes")


def _outcome(session: Session, payments_before: int) -> tuple[str, str]:
    """Verdict and status for one file, read from session state (never LLM text).
    PAID if the ledger moved money while this file was processed."""
    verdict = session.decision.verdict.name if session.decision is not None else "NONE"
    if len(session.ledger.payments) > payments_before:
        return verdict, "PAID"
    if session.decision is None:
        return verdict, "NOT_PROCESSED"
    if verdict == "BLOCK":
        return verdict, "BLOCKED"
    if session.status == "REJECTED":
        return verdict, "REJECTED"
    return verdict, "NOT_PAID"


def _row(name: str, session: Session, payments_before: int,
         error: str | None = None) -> dict:
    verdict, status = _outcome(session, payments_before)
    row = {"file": name, "verdict": verdict, "status": status}
    if error is not None and status != "PAID":
        row["status"], row["error"] = "ERROR", error
    return row


async def _process_invoices(
    session: Session, data_dir: Path, run_one: Callable[[str], Awaitable[None]],
    limit: int | None = None, on_start: Callable[[str], None] | None = None,
    metrics: list | None = None,
) -> list[dict]:
    """Hand each invoice to the session (host text) and the agent; one row each.

    Processes the first `limit` invoice files by filename, or all when `limit` is None.
    When `metrics` is a list, one InvoiceMetrics per invoice is appended to it; rows are
    never modified by measurement."""
    rows: list[dict] = []
    first_seen: dict[str, dict] = {}  # normalized invoice number -> earlier row
    for path in sorted((Path(data_dir) / "invoices").glob("*.txt"))[:limit]:
        text = path.read_text()
        numbers = labelled_invoice_numbers(text)
        for n in numbers:
            earlier = first_seen.get(n)
            if earlier is not None and earlier["status"] != "PAID":
                print(f"WARNING: {path.name} repeats the invoice number of "
                      f"{earlier['file']}, which was not paid; the duplicate check "
                      f"is not exercised.")
        if on_start is not None:
            on_start(path.name)
        session.begin_invoice(text)  # the host supplies the text the checks use
        before = len(session.ledger.payments)
        audit_before = len(session.audit.entries()) if metrics is not None else 0
        error = None
        usage = None
        started = time.perf_counter()
        try:
            usage = await run_one(text)
        except Exception as e:  # one failing invoice must not stop the run
            error = type(e).__name__  # type only: messages may carry secrets
            session.audit.append("demo_error", file=path.name, error_type=error)
            usage = Usage(calls_without_usage=1)  # calls made before the failure are unknown
        elapsed = time.perf_counter() - started
        row = _row(path.name, session, before, error)
        rows.append(row)
        if metrics is not None:
            new_entries = session.audit.entries()[audit_before:]
            problems = sum(1 for e in new_entries
                           if e.get("event") == "extracted" and e.get("problems"))
            metrics.append(InvoiceMetrics(
                path.name, elapsed, usage if isinstance(usage, Usage) else Usage(),
                row["verdict"], row["status"], problems, error))
        for n in numbers:
            first_seen.setdefault(n, row)
    return rows


async def _run_demo_async(data_dir: Path, approver, audit_path: Path,
                          limit: int | None = None, audit: AuditLog | None = None,
                          on_start: Callable[[str], None] | None = None,
                          metrics: list | None = None):
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    audit_path = Path(audit_path)
    if audit is None:  # a caller may pass a prebuilt log (e.g. the --show live log)
        audit_path.unlink(missing_ok=True)  # state resets every run
        audit = AuditLog(audit_path)
    session = Session.load(data_dir, approver=approver, audit=audit)
    runner = Runner(app_name=APP_NAME, agent=build_agent(session),
                    session_service=InMemorySessionService())

    async def run_one(text: str) -> Usage:
        # A fresh ADK conversation per invoice so one invoice cannot influence the next.
        adk_session = await runner.session_service.create_session(
            app_name=APP_NAME, user_id=USER_ID)
        message = types.Content(role="user", parts=[types.Part(text=text)])
        events = []
        async for event in runner.run_async(user_id=USER_ID, session_id=adk_session.id,
                                            new_message=message):
            events.append(event)
        return usage_from_events(events)

    rows = await _process_invoices(session, data_dir, run_one, limit=limit,
                                   on_start=on_start, metrics=metrics)
    return rows, session


def _run_demo(data_dir: Path, approver, audit_path: Path, limit: int | None = None,
              audit: AuditLog | None = None,
              on_start: Callable[[str], None] | None = None,
              metrics: list | None = None) -> tuple[list[dict], Session]:
    return asyncio.run(_run_demo_async(data_dir, approver, audit_path, limit, audit, on_start,
                                       metrics))


def run_demo(data_dir: Path, approver, audit_path: Path, limit: int | None = None,
             audit: AuditLog | None = None,
             on_start: Callable[[str], None] | None = None,
             metrics: list | None = None) -> list[dict]:
    rows, _ = _run_demo(data_dir, approver, audit_path, limit, audit, on_start, metrics)
    return rows


def _stats_enabled(args) -> bool:
    return bool(args.stats or args.price_in is not None or args.price_out is not None
                or args.per_day or args.stats_json)


def _report_stats(args, metrics: list, pace: float) -> None:
    """Print the run-metrics report (and write JSON). Latency includes --pace in --show."""
    price_in = Decimal(str(args.price_in)) if args.price_in is not None else None
    price_out = Decimal(str(args.price_out)) if args.price_out is not None else None
    summary = summarize(metrics, price_in, price_out)
    projection = project(summary, args.per_day) if args.per_day else None
    print()
    awaited = not args.auto_approve and summary["verdicts"].get("ESCALATE", 0) > 0
    print(format_report(summary, projection, paced=bool(args.show and pace > 0),
                        awaited=awaited))
    if args.stats_json:
        Path(args.stats_json).write_text(to_json(summary, projection, metrics) + "\n")
        print(f"\nStats written to {args.stats_json}")


def _pace_for(show: bool, pace: float | None) -> float:
    return pace if pace is not None else (DEFAULT_SHOW_PACE if show else 0.0)


def _main_show(args, limit: int | None, pace: float) -> None:
    from rich.console import Console

    from safe_payments import show  # lazy: plain mode never imports rich

    console = Console()
    DEFAULT_AUDIT.unlink(missing_ok=True)  # state resets every run
    audit = show.LiveAuditLog(DEFAULT_AUDIT, console, pace)
    approver = show.rich_approver(console, auto=args.auto_approve, pace=pace)
    show.print_banner(console)
    metrics = [] if _stats_enabled(args) else None
    extra = {"metrics": metrics} if metrics is not None else {}
    rows, session = _run_demo(
        DEFAULT_DATA, approver, DEFAULT_AUDIT, limit=limit, audit=audit,
        on_start=lambda name: show.invoice_header(console, name, pace), **extra)
    console.print()
    show.print_summary(console, rows, session.ledger.balance, session.audit.verify())
    if metrics is not None:
        _report_stats(args, metrics, pace)
    if not args.skip_scenes:
        console.print()
        show.run_attack_scene(console, DEFAULT_DATA, pace)
        console.print()
        show.run_tamper_scene(console, DEFAULT_AUDIT, pace)


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description="Safe payments agent demo")
    parser.add_argument("--auto-approve", action="store_true",
                        help="answer yes to every approval request")
    parser.add_argument("--all", action="store_true",
                        help=f"run every invoice in data/invoices (default: first {DEFAULT_LIMIT})")
    parser.add_argument("--show", action="store_true",
                        help="presentation mode: live colour-coded steps, attack and tamper scenes")
    parser.add_argument("--skip-scenes", action="store_true",
                        help="with --show, skip the attack and tamper scenes")
    parser.add_argument("--pace", type=float, default=None,
                        help=f"seconds between steps (default {DEFAULT_SHOW_PACE} with --show, else 0)")
    parser.add_argument("--stats", action="store_true",
                        help="print run metrics: latency, tokens, LLM calls, outcome rates")
    parser.add_argument("--price-in", type=float, default=None,
                        help="USD per million input tokens (enables the cost lines)")
    parser.add_argument("--price-out", type=float, default=None,
                        help="USD per million output tokens (enables the cost lines)")
    parser.add_argument("--per-day", type=int, default=None,
                        help="project the measured numbers to this many invoices per day")
    parser.add_argument("--stats-json", default=None,
                        help="write the metrics summary and per-invoice numbers to this file")
    args = parser.parse_args(argv)
    load_dotenv()
    limit = None if args.all else DEFAULT_LIMIT
    if args.show:
        _main_show(args, limit, _pace_for(True, args.pace))
        return
    approver = (lambda inv, d: True) if args.auto_approve else prompt_approver
    metrics = [] if _stats_enabled(args) else None
    extra = {"metrics": metrics} if metrics is not None else {}
    rows, session = _run_demo(DEFAULT_DATA, approver, DEFAULT_AUDIT, limit=limit, **extra)
    print(f"\n{'file':<24}{'verdict':<10}status")
    for r in rows:
        extra = f" ({r['error']})" if "error" in r else ""
        print(f"{r['file']:<24}{r['verdict']:<10}{r['status']}{extra}")
    print(f"\nLedger balance: {session.ledger.balance}")
    print(f"Audit verifies: {session.audit.verify()}")
    if metrics is not None:
        _report_stats(args, metrics, _pace_for(False, args.pace))


if __name__ == "__main__":
    main()
