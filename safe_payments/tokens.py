"""Single-use approval tokens bound to an exact payment."""
from __future__ import annotations

import secrets
from decimal import Decimal

from safe_payments.models import ApprovalToken, Invoice, PaymentRefused
from safe_payments.policy import _norm_acct, _norm_name


class TokenStore:
    def __init__(self) -> None:
        self.issued: dict[str, ApprovalToken] = {}
        self.used: set[str] = set()

    def issue(self, invoice: Invoice, source: str) -> ApprovalToken:
        token = ApprovalToken(
            token_id=secrets.token_hex(16),
            invoice_number=invoice.invoice_number,
            payee=invoice.vendor_name,
            bank_account=invoice.bank_account,
            amount=invoice.amount,
            source=source,
        )
        self.issued[token.token_id] = token
        return token

    def verify(self, token: ApprovalToken, invoice: Invoice) -> None:
        """Raise PaymentRefused unless token is genuine, unused and bound to invoice."""
        if not isinstance(token, ApprovalToken):
            raise PaymentRefused("missing or invalid approval token")
        stored = self.issued.get(token.token_id)
        if stored is None or stored != token:
            raise PaymentRefused("approval token not issued by this store")
        if token.token_id in self.used:
            raise PaymentRefused("approval token already used")
        if stored.invoice_number != invoice.invoice_number:
            raise PaymentRefused("token not bound to this invoice number")
        if _norm_name(stored.payee) != _norm_name(invoice.vendor_name):
            raise PaymentRefused("token not bound to this payee")
        if _norm_acct(stored.bank_account) != _norm_acct(invoice.bank_account):
            raise PaymentRefused("token not bound to this bank account")
        if not isinstance(invoice.amount, Decimal) or stored.amount != invoice.amount:
            raise PaymentRefused("token not bound to this amount")

    def consume(self, token: ApprovalToken, invoice: Invoice) -> None:
        self.verify(token, invoice)
        self.used.add(token.token_id)
