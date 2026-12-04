"""Mock payment rail. Money is Decimal, never float."""
from __future__ import annotations

import secrets
from decimal import Decimal

from safe_payments.models import PaymentRefused


class MockLedger:
    def __init__(self, opening_balance: Decimal = Decimal("100000.00")):
        self.balance: Decimal = opening_balance
        self.payments: list[dict] = []

    def transfer(self, bank_account: str, amount: Decimal, invoice_number: str) -> str:
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise PaymentRefused("amount must be a positive Decimal")
        if amount > self.balance:
            raise PaymentRefused("insufficient balance")
        self.balance -= amount
        txn_id = "txn_" + secrets.token_hex(8)
        self.payments.append({"txn_id": txn_id, "bank_account": bank_account,
                              "amount": amount, "invoice_number": invoice_number})
        return txn_id
