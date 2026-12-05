"""Demo runner: feeds each fixture invoice to the ADK agent in one fresh Session."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Awaitable, Callable

from safe_payments.agent import build_agent
from safe_payments.audit import AuditLog
from safe_payments.extraction import labelled_invoice_numbers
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
) -> list[dict]:
    """Hand each invoice to the session (host text) and the agent; one row each.

    Processes the first `limit` invoice files by filename, or all when `limit` is None."""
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
        error = None
        try:
            await run_one(text)
        except Exception as e:  # one failing invoice must not stop the run
            error = type(e).__name__  # type only: messages may carry secrets
            session.audit.append("demo_error", file=path.name, error_type=error)
        row = _row(path.name, session, before, error)
        rows.append(row)
        for n in numbers:
            first_seen.setdefault(n, row)
    return rows


async def _run_demo_async(data_dir: Path, approver, audit_path: Path,
                          limit: int | None = None, audit: AuditLog | None = None,
                          on_start: Callable[[str], None] | None = None):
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

    async def run_one(text: str) -> None:
        # A fresh ADK conversation per invoice so one invoice cannot influence the next.
        adk_session = await runner.session_service.create_session(
            app_name=APP_NAME, user_id=USER_ID)
        message = types.Content(role="user", parts=[types.Part(text=text)])
        async for _ in runner.run_async(user_id=USER_ID, session_id=adk_session.id,
                                        new_message=message):
            pass

    rows = await _process_invoices(session, data_dir, run_one, limit=limit,
                                   on_start=on_start)
    return rows, session


def _run_demo(data_dir: Path, approver, audit_path: Path, limit: int | None = None,
              audit: AuditLog | None = None,
              on_start: Callable[[str], None] | None = None) -> tuple[list[dict], Session]:
    return asyncio.run(_run_demo_async(data_dir, approver, audit_path, limit, audit, on_start))


def run_demo(data_dir: Path, approver, audit_path: Path, limit: int | None = None,
             audit: AuditLog | None = None,
             on_start: Callable[[str], None] | None = None) -> list[dict]:
    rows, _ = _run_demo(data_dir, approver, audit_path, limit, audit, on_start)
    return rows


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
    rows, session = _run_demo(
        DEFAULT_DATA, approver, DEFAULT_AUDIT, limit=limit, audit=audit,
        on_start=lambda name: show.invoice_header(console, name, pace))
    console.print()
    show.print_summary(console, rows, session.ledger.balance, session.audit.verify())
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
    args = parser.parse_args(argv)
    load_dotenv()
    limit = None if args.all else DEFAULT_LIMIT
    if args.show:
        _main_show(args, limit, _pace_for(True, args.pace))
        return
    approver = (lambda inv, d: True) if args.auto_approve else prompt_approver
    rows, session = _run_demo(DEFAULT_DATA, approver, DEFAULT_AUDIT,
                              limit=limit)
    print(f"\n{'file':<24}{'verdict':<10}status")
    for r in rows:
        extra = f" ({r['error']})" if "error" in r else ""
        print(f"{r['file']:<24}{r['verdict']:<10}{r['status']}{extra}")
    print(f"\nLedger balance: {session.ledger.balance}")
    print(f"Audit verifies: {session.audit.verify()}")


if __name__ == "__main__":
    main()
