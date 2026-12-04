"""Deterministic cross-check of LLM-extracted invoice fields against raw text."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from safe_payments.models import Invoice

_AMOUNT = re.compile(
    r"(?<![\w.,\-])(?P<pre>[-\u2212(]?\s*[$\u20ac\u00a3]?\s*)"
    r"(?P<num>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"(?![\w]|,\d|\.\d|-\d)"
)


def _numeric_tokens(text: str) -> set[Decimal]:
    """Standalone positive amounts only; ids, dates, negatives are skipped."""
    out: set[Decimal] = set()
    for m in _AMOUNT.finditer(text):
        if "-" in m["pre"] or "\u2212" in m["pre"] or "(" in m["pre"]:
            continue
        try:
            out.add(Decimal(m["num"].replace(",", "")))
        except InvalidOperation:
            continue
    return out


def _token_present(value: str, text: str) -> bool:
    pat = r"(?<![A-Za-z0-9])" + re.escape(value) + r"(?![A-Za-z0-9])"
    return re.search(pat, text) is not None


def _account_present(account: str, text: str) -> bool:
    chars = re.sub(r"\s+", "", account)
    if not chars:
        return False
    pat = (
        r"(?<![A-Za-z0-9])"
        + r"\s?".join(re.escape(c) for c in chars)
        + r"(?![A-Za-z0-9])"
    )
    return re.search(pat, text, re.IGNORECASE) is not None


def find_extraction_problems(invoice: Invoice) -> list[str]:
    """Return one problem per field not found in raw_text; [] means verified."""
    text = invoice.raw_text
    problems: list[str] = []

    number = invoice.invoice_number.strip()
    if not number or not _token_present(number, text):
        problems.append(f"invoice_number {invoice.invoice_number!r} not found in source text")
    if not invoice.vendor_name.strip() or invoice.vendor_name.lower() not in text.lower():
        problems.append(f"vendor_name {invoice.vendor_name!r} not found in source text")
    if not _account_present(invoice.bank_account, text):
        problems.append(f"bank_account {invoice.bank_account!r} not found in source text")
    if invoice.amount not in _numeric_tokens(text):
        problems.append(f"amount {invoice.amount} not found in source text")
    return problems
