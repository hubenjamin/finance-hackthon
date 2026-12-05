"""Presentation mode for the demo: a live, colour-coded view of what the audit log records.

Nothing here can influence a decision. `LiveAuditLog` only renders events after they are
appended, and `rich_approver` answers the approval prompt with the same fail-closed
y/yes rule as the plain prompt. Every value that came from an invoice or the LLM is
escaped and stripped of control characters before it reaches the terminal.
"""
from __future__ import annotations

import time
import unicodedata
from decimal import Decimal
from pathlib import Path
from typing import Callable

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from safe_payments.audit import AuditLog
from safe_payments.models import Invoice, PolicyDecision

OPENING_BALANCE = Decimal("100000.00")
VERDICT_STYLE = {"APPROVE": "green", "ESCALATE": "yellow", "BLOCK": "red"}
STATUS_STYLE = {"PAID": "green", "BLOCKED": "red", "REJECTED": "yellow",
                "ERROR": "red", "NOT_PROCESSED": "dim"}


def _pause(seconds: float) -> None:
    if seconds and seconds > 0:
        time.sleep(seconds)


def _safe(value) -> str:
    """Printable, markup-safe text for any untrusted value."""
    text = "".join(c for c in str(value) if unicodedata.category(c) not in ("Cc", "Cf"))
    return escape(text)


def _money(value) -> str:
    return f"{Decimal(str(value)):,.2f}"


def _say(console: Console, text: str = "") -> None:
    console.print(text, soft_wrap=True, highlight=False)


def print_banner(console: Console) -> None:
    console.print(Panel.fit(
        "[bold]Safe Payments Agent[/bold]\nThe LLM proposes. Code decides. Humans approve risk.",
        border_style="cyan"))


def invoice_header(console: Console, filename: str, pace: float = 0.0) -> None:
    console.rule(f"[bold cyan]{_safe(filename)}[/bold cyan]")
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
            _safe(r.get("file")),
            f"[{VERDICT_STYLE.get(verdict, 'white')}]{_safe(verdict)}[/]",
            f"[{STATUS_STYLE.get(status, 'white')}]{_safe(status)}[/]{extra}")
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
        _say(console, f"  vendor          {_safe(invoice.vendor_name)}")
        _say(console, f"  invoice number  {_safe(invoice.invoice_number)}")
        _say(console, f"  amount          {_safe(invoice.currency)} {_safe(invoice.amount)}")
        _say(console, f"  bank account    {_safe(invoice.bank_account)}")
        _say(console, "  why it needs you:")
        for r in decision.results:
            _say(console, f"    - [bold]{_safe(r.rule)}[/bold]: {_safe(r.reason)}")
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
