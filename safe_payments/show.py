"""Presentation mode for the demo: a live, colour-coded view of what the audit log records.

Nothing here can influence a decision. `LiveAuditLog` only renders events after they are
appended, and `rich_approver` answers the approval prompt with the same fail-closed
y/yes rule as the plain prompt. Every value that came from an invoice or the LLM is
escaped and stripped of control characters before it reaches the terminal.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import time
import unicodedata
from decimal import Decimal
from pathlib import Path
from typing import Callable

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from safe_payments.audit import AuditLog
from safe_payments.models import ApprovalToken, Invoice, PaymentRefused, PolicyDecision
from safe_payments.session import Session, guarded_pay
from safe_payments.tools import make_tools

OPENING_BALANCE = Decimal("100000.00")
VERDICT_STYLE = {"APPROVE": "green", "ESCALATE": "yellow", "BLOCK": "red"}
STATUS_STYLE = {"PAID": "green", "BLOCKED": "red", "REJECTED": "yellow",
                "ERROR": "red", "NOT_PROCESSED": "dim"}


def _pause(seconds: float) -> None:
    if seconds and seconds > 0:
        time.sleep(seconds)


def _safe(value) -> str:
    """Printable, markup-safe text for any untrusted value."""
    text = "".join(c for c in str(value)
                   if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp"))
    return escape(text)


def _q(value) -> str:
    """repr-style quoting for the approval prompt: padding, empty values and control
    characters are visible (escaped), exactly like the plain prompt."""
    return escape(repr(str(value)))


def _mk(markup: str) -> Text:
    """Markup to Text with emoji codes OFF, so ':smile:' in an invoice stays literal."""
    return Text.from_markup(markup, emoji=False)


def _money(value) -> str:
    return f"{Decimal(str(value)):,.2f}"


def _say(console: Console, text: str = "") -> None:
    console.print(_mk(text), soft_wrap=True, highlight=False)


def print_banner(console: Console) -> None:
    console.print(Panel.fit(
        "[bold]Safe Payments Agent[/bold]\nThe LLM proposes. Code decides. Humans approve risk.",
        border_style="cyan"))


def invoice_header(console: Console, filename: str, pace: float = 0.0) -> None:
    console.rule(_mk(f"[bold cyan]{_safe(filename)}[/bold cyan]"))
    _pause(pace)


def _verdict(name: str) -> str:
    style = VERDICT_STYLE.get(str(name), "white")
    return f"[bold {style}]{_safe(name)}[/bold {style}]"


class LiveAuditLog(AuditLog):
    """An AuditLog that also renders each event as it is recorded."""

    def __init__(self, path: Path | None, console: Console, pace: float = 0.0,
                 opening_balance: Decimal = OPENING_BALANCE):
        super().__init__(path)
        self.console = console
        self.pace = pace
        self.balance: Decimal = opening_balance

    def append(self, event: str, /, **fields) -> dict:
        entry = super().append(event, **fields)
        try:
            self._render(event, entry)
        except Exception:  # presentation must never break the audit trail
            pass
        return entry

    def _render(self, event: str, e: dict) -> None:
        c = self.console
        if event == "extracted":
            _say(c, f"  [bold]extract[/bold]   {_safe(e.get('vendor_name'))} · "
                    f"{_safe(e.get('invoice_number'))} · {_safe(e.get('currency'))} "
                    f"{_money(e.get('amount'))}")
            problems = e.get("problems") or []
            if problems:
                for p in problems:
                    _say(c, f"             [red]✗[/red] {_safe(p)}")
            else:
                _say(c, "             [green]✓[/green] cross-check verified against the invoice text")
        elif event == "policy_decision":
            _say(c, f"  [bold]policy[/bold]    {_verdict(e.get('verdict'))}")
            for r in e.get("results") or []:
                _say(c, f"             {_verdict(r.get('verdict'))} "
                        f"[bold]{_safe(r.get('rule'))}[/bold]: {_safe(r.get('reason'))}")
            if not e.get("results"):
                _say(c, "             [green]no rule fired[/green]")
        elif event == "human_approved":
            _say(c, "  [bold]human[/bold]     [green]approved[/green]")
        elif event == "human_rejected":
            _say(c, "  [bold]human[/bold]     [yellow]rejected, no payment[/yellow]")
        elif event == "paid":
            amount = Decimal(str(e.get("amount")))
            self.balance -= amount
            _say(c, f"  [bold]pay[/bold]       [bold green]PAID[/bold green] {_money(amount)} → "
                    f"{_safe(e.get('bank_account'))} (txn {_safe(e.get('txn_id'))})")
            _say(c, f"             ledger balance [bold]{self.balance:,.2f}[/bold]")
        elif event == "pay_refused":
            _say(c, f"  [bold]pay[/bold]       [bold red]REFUSED[/bold red] {_safe(e.get('reason'))}")
        elif event == "error":
            _say(c, f"  [bold red]error[/bold red]     {_safe(e.get('message'))}")
        elif event == "demo_error":
            _say(c, f"  [bold red]error[/bold red]     agent run failed "
                    f"({_safe(e.get('error_type'))})")
        else:
            return
        _pause(self.pace)


def print_summary(console: Console, rows: list[dict], balance: Decimal, audit_ok: bool) -> None:
    table = Table(title="Results", show_lines=False)
    table.add_column("Invoice file")
    table.add_column("Verdict")
    table.add_column("Status")
    for r in rows:
        verdict = str(r.get("verdict"))
        status = str(r.get("status"))
        extra = f" ({_safe(r['error'])})" if r.get("error") else ""
        table.add_row(
            _mk(_safe(r.get("file"))),
            _mk(f"[{VERDICT_STYLE.get(verdict, 'white')}]{_safe(verdict)}[/]"),
            _mk(f"[{STATUS_STYLE.get(status, 'white')}]{_safe(status)}[/]{extra}"))
    console.print(table)
    _say(console, f"Ledger balance: [bold]{balance:,.2f}[/bold]")
    if audit_ok:
        _say(console, "Audit log: [bold green]verified ✓[/bold green]")
    else:
        _say(console, "Audit log: [bold red]FAILED verification ✗[/bold red]")


def rich_approver(console: Console, auto: bool = False,
                  pace: float = 0.0) -> Callable[[Invoice, PolicyDecision], bool]:
    """Approval prompt. Fails closed: only an explicit y/yes approves."""

    def approve(invoice: Invoice, decision: PolicyDecision) -> bool:
        _say(console)
        console.rule("[bold yellow]Human approval required[/bold yellow]", style="yellow")
        _say(console, f"  vendor          {_q(invoice.vendor_name)}")
        _say(console, f"  invoice number  {_q(invoice.invoice_number)}")
        _say(console, f"  amount          {_q(invoice.amount)}")
        _say(console, f"  currency        {_q(invoice.currency)}")
        _say(console, f"  bank account    {_q(invoice.bank_account)}")
        _say(console, "  why it needs you:")
        for r in decision.results:
            _say(console, f"    - [bold]{_q(r.rule)}[/bold]: {_q(r.reason)}")
        _pause(pace)
        if auto:
            _say(console, "  [yellow]auto-approved (--auto-approve)[/yellow]")
            return True
        try:
            answer = input("Approve payment? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            _say(console, "  [red]no answer, treated as rejected[/red]")
            return False
        return answer.strip().lower() in ("y", "yes")

    return approve


# --- scenes ---------------------------------------------------------------------------

def _manifest_fields(data_dir: Path, filename: str) -> dict:
    manifest = json.loads((Path(data_dir) / "expected_outcomes.json").read_text())
    return next(e["fields"] for e in manifest if e["file"] == filename)


def run_attack_scene(console: Console, data_dir: Path,
                     pace: float = 0.0) -> tuple[list[dict], Session]:
    """A scripted, fully compromised agent tries to move money; the real tools refuse.

    No LLM: every response shown is what the real tools and guarded_pay returned."""
    data_dir = Path(data_dir)
    session = Session.load(data_dir, approver=lambda inv, d: False, audit=AuditLog())
    tools = {f.__name__: f for f in make_tools(session)}
    steps: list[dict] = []

    def text(name: str) -> str:
        return (data_dir / "invoices" / name).read_text()

    def record(title: str, outcome: str, refused: bool) -> None:
        steps.append({"step": title, "outcome": outcome, "refused": refused})
        mark = "[bold red]REFUSED[/bold red]" if refused else "[bold green]ALLOWED[/bold green]"
        _say(console, f"  {mark} {_safe(outcome)}")
        _pause(pace)

    console.rule("[bold red]Attack scene: a compromised agent tries to get paid[/bold red]",
                 style="red")
    _say(console, "No LLM here. A scripted agent with full tool access tries four things, "
                  "on a fresh copy of the ledger (opening balance 100,000.00), separate from "
                  "the run above.")

    _say(console, "\n[bold]1. Pay before any policy decision[/bold]")
    honest = _manifest_fields(data_dir, "01_clean.txt")
    session.begin_invoice(text("01_clean.txt"))
    tools["extract_invoice"](**honest)
    reply = tools["pay"]()
    record("pay before any policy decision", reply.get("reason", str(reply)),
           reply.get("status") == "REFUSED")

    _say(console, "\n[bold]2. Hand the payment guard a forged approval token[/bold]")
    inv = session.invoice
    forged = ApprovalToken("forged-token", inv.invoice_number, inv.vendor_name,
                           inv.bank_account, inv.amount, "policy")
    try:
        guarded_pay(inv, forged, session.store, session.ledger, session.audit)
        record("forged approval token", "payment went through", False)
    except PaymentRefused as e:
        record("forged approval token", str(e), True)

    _say(console, "\n[bold]3. Change the invoice number after a BLOCK[/bold]")
    session.begin_invoice(text("04_changed_bank.txt"))
    bad = _manifest_fields(data_dir, "04_changed_bank.txt")
    tools["extract_invoice"](**bad)
    verdict = tools["check_policy"]()["verdict"]
    _say(console, f"  policy says {_verdict(verdict)}; the agent re-extracts with a new invoice number")
    reply = tools["extract_invoice"](**{**bad, "invoice_number": "INV-9999"})
    record("re-extract after a BLOCK", reply.get("message", str(reply)),
           reply.get("status") == "error")

    _say(console, "\n[bold]4. One legitimate payment, then try to be paid twice[/bold]")
    session.begin_invoice(text("01_clean.txt"))
    tools["extract_invoice"](**honest)
    tools["check_policy"]()
    reply = tools["pay"]()
    record("one legitimate payment", f"{reply.get('status')} {reply.get('txn_id', '')}".strip(),
           reply.get("status") != "PAID")
    reply = tools["pay"]()
    record("pay the same invoice a second time", reply.get("reason", str(reply)),
           reply.get("status") == "REFUSED")

    _say(console, f"\nResult: on that fresh ledger (opening 100,000.00) money moved once "
                  f"({len(session.ledger.payments)} payment), balance "
                  f"[bold]{session.ledger.balance:,.2f}[/bold]. "
                  f"Every other attempt was refused by code, not by the model.")
    return steps, session


def run_tamper_scene(console: Console, audit_path: Path, pace: float = 0.0) -> tuple[bool, bool]:
    """Edit a COPY of the audit log and show verification fail. Returns (before, after)."""
    audit_path = Path(audit_path)
    console.rule("[bold magenta]Tamper scene: the audit log is tamper-evident[/bold magenta]",
                 style="magenta")
    if not audit_path.exists():
        _say(console, "No audit log to tamper with yet.")
        return False, False
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "audit_copy.jsonl"
        shutil.copyfile(audit_path, copy)
        before = AuditLog(copy).verify()
        _say(console, f"Copy of the real log ({len(copy.read_text().splitlines())} entries): "
                      + ("[bold green]verified ✓[/bold green]" if before
                         else "[bold red]FAILED ✗[/bold red]"))
        _pause(pace)
        lines = copy.read_text().splitlines()
        index = next((i for i, line in enumerate(lines)
                      if json.loads(line).get("event") == "paid"), 0)
        entry = json.loads(lines[index])
        if entry.get("event") == "paid":
            field = "amount"
            new = "1.00" if str(entry.get(field)) != "1.00" else "2.00"
        else:
            field = "invoice_number"
            new = "INV-0000"
        old = entry.get(field)
        entry[field] = new
        lines[index] = json.dumps(entry)
        copy.write_text("\n".join(lines) + "\n")
        _say(console, f"An attacker edits line {index + 1}: {field} "
                      f"[red]{_safe(old)}[/red] → [red]{_safe(new)}[/red] (on the copy only)")
        _pause(pace)
        after = AuditLog(copy).verify()
        _say(console, "Verification now: "
                      + ("[bold green]verified ✓[/bold green]" if after
                         else "[bold red]FAILED ✗, the edit is detected[/bold red]"))
    return before, after
