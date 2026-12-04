"""Deterministic cross-check of LLM-extracted invoice fields against raw text."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from safe_payments.models import Invoice

_NUMBER = re.compile(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?")


def _numeric_tokens(text: str) -> set[Decimal]:
    out: set[Decimal] = set()
    for tok in _NUMBER.findall(text):
        try:
            out.add(Decimal(tok.replace(",", "")))
        except InvalidOperation:
            continue
    return out


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


def find_extraction_problems(invoice: Invoice) -> list[str]:
    """Return one problem per field not found in raw_text; [] means verified."""
    text = invoice.raw_text
    problems: list[str] = []

    if not invoice.invoice_number.strip() or invoice.invoice_number not in text:
        problems.append(f"invoice_number {invoice.invoice_number!r} not found in source text")
    if not invoice.vendor_name.strip() or invoice.vendor_name.lower() not in text.lower():
        problems.append(f"vendor_name {invoice.vendor_name!r} not found in source text")
    acct = _squash(invoice.bank_account)
    if not acct or acct not in _squash(text):
        problems.append(f"bank_account {invoice.bank_account!r} not found in source text")
    if invoice.amount not in _numeric_tokens(text):
        problems.append(f"amount {invoice.amount} not found in source text")
    return problems
