"""Guarded payment path and the per-run Session state."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Callable

from safe_payments.audit import AuditLog
from safe_payments.models import (
    ApprovalToken,
    Invoice,
    PaymentRefused,
    PolicyDecision,
    Vendor,
)
from safe_payments.policy import _norm_name
from safe_payments.rails import MockLedger
from safe_payments.tokens import TokenStore


def guarded_pay(
    invoice: Invoice,
    token: ApprovalToken | None,
    store: TokenStore,
    ledger: MockLedger,
    audit: AuditLog,
) -> str:
    """The only path money may take. Validate, transfer, then burn the token."""
    try:
        if token is None:
            raise PaymentRefused("no approval token")
        store.verify(token, invoice)
        txn = ledger.transfer(invoice.bank_account, invoice.amount, invoice.invoice_number)
        store.consume(token, invoice)  # only after a successful transfer
    except PaymentRefused as e:
        audit.append("pay_refused", invoice_number=invoice.invoice_number, reason=str(e))
        raise
    audit.append("paid", invoice_number=invoice.invoice_number, amount=invoice.amount,
                 bank_account=invoice.bank_account, txn_id=txn, token_id=token.token_id)
    return txn


class Session:
    """Holds ledger, tokens, audit and the single current invoice being processed."""

    def __init__(
        self,
        vendors: dict[str, Vendor],
        purchase_orders: dict[str, Decimal],
        approver: Callable[[Invoice, PolicyDecision], bool],
        audit: AuditLog | None = None,
        limit: Decimal = Decimal("5000.00"),
    ) -> None:
        self.vendors = vendors
        self.purchase_orders = purchase_orders
        self.approver = approver
        self.audit = audit if audit is not None else AuditLog()
        self.limit = limit
        self.ledger = MockLedger()
        self.store = TokenStore()
        self.paid: list[Invoice] = []
        self.begin_invoice()

    def begin_invoice(self, raw_text: str | None = None) -> None:
        """Host-only: start a new document. Stores the raw text the extraction is
        cross-checked against and clears invoice, decision, token and status.
        Without raw text the session cannot extract."""
        self.raw_text: str | None = raw_text
        self.invoice: Invoice | None = None
        self.problems: list[str] = []
        self.decision: PolicyDecision | None = None
        self.token: ApprovalToken | None = None
        self.status: str | None = None

    @classmethod
    def load(cls, data_dir: Path, approver, audit: AuditLog | None = None) -> "Session":
        data_dir = Path(data_dir)
        raw_vendors = json.loads((data_dir / "vendors.json").read_text())
        vendors = {_norm_name(v["name"]): Vendor(v["name"], v["bank_account"])
                   for v in raw_vendors}
        raw_pos = json.loads((data_dir / "purchase_orders.json").read_text())
        pos = {k: Decimal(str(v)) for k, v in raw_pos.items()}
        return cls(vendors, pos, approver, audit)
