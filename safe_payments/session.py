"""Guarded payment path. Keep imports light; Session is added later."""
from __future__ import annotations

from safe_payments.audit import AuditLog
from safe_payments.models import ApprovalToken, Invoice, PaymentRefused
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
