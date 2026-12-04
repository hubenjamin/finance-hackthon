"""Demo runner: feeds each fixture invoice to the ADK agent in one fresh Session."""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from safe_payments.agent import build_agent
from safe_payments.audit import AuditLog
from safe_payments.session import Session

APP_NAME = "safe_payments"
USER_ID = "demo"
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA = ROOT / "data"
DEFAULT_AUDIT = ROOT / "demo_audit.jsonl"


def prompt_approver(invoice, decision) -> bool:
    print(f"\nApproval requested: {invoice.vendor_name} {invoice.invoice_number} "
          f"{invoice.amount} {invoice.currency}")
    for r in decision.results:
        print(f"  - {r.rule}: {r.reason}")
    return input("Approve payment? [y/N] ").strip().lower() in ("y", "yes")


def _outcome(session: Session) -> tuple[str, str]:
    """Verdict and final status, read from session state (never from LLM text)."""
    if session.decision is None:
        return "NONE", "NOT_PROCESSED"
    verdict = session.decision.verdict.name
    if session.status == "PAID":
        return verdict, "PAID"
    if verdict == "BLOCK":
        return verdict, "BLOCKED"
    if session.status == "REJECTED":
        return verdict, "REJECTED"
    return verdict, "NOT_PAID"


async def _run_demo(data_dir: Path, approver, audit_path: Path):
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    audit_path = Path(audit_path)
    audit_path.unlink(missing_ok=True)  # state resets every run
    audit = AuditLog(audit_path)
    session = Session.load(data_dir, approver=approver, audit=audit)
    runner = Runner(app_name=APP_NAME, agent=build_agent(session),
                    session_service=InMemorySessionService())
    rows = []
    for path in sorted((Path(data_dir) / "invoices").glob("*.txt")):
        text = path.read_text()
        session.begin_invoice(text)  # the host supplies the text the checks use
        # A fresh ADK conversation per invoice so one invoice cannot influence the next.
        adk_session = await runner.session_service.create_session(
            app_name=APP_NAME, user_id=USER_ID)
        message = types.Content(role="user", parts=[types.Part(text=text)])
        async for _ in runner.run_async(user_id=USER_ID, session_id=adk_session.id,
                                        new_message=message):
            pass
        verdict, status = _outcome(session)
        rows.append({"file": path.name, "verdict": verdict, "status": status})
    return rows, session


def run_demo(data_dir: Path, approver, audit_path: Path) -> list[dict]:
    rows, session = asyncio.run(_run_demo(data_dir, approver, audit_path))
    run_demo.last_session = session  # for the CLI summary
    return rows


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description="Safe payments agent demo")
    parser.add_argument("--auto-approve", action="store_true",
                        help="answer yes to every approval request")
    args = parser.parse_args(argv)
    load_dotenv()
    approver = (lambda inv, d: True) if args.auto_approve else prompt_approver
    rows = run_demo(DEFAULT_DATA, approver, DEFAULT_AUDIT)
    session = run_demo.last_session
    print(f"\n{'file':<24}{'verdict':<10}status")
    for r in rows:
        print(f"{r['file']:<24}{r['verdict']:<10}{r['status']}")
    print(f"\nLedger balance: {session.ledger.balance}")
    print(f"Audit verifies: {session.audit.verify()}")


if __name__ == "__main__":
    main()
