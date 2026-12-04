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


_INVOICE_LABEL = re.compile(
    r"^[ \t]*invoice[ \t]*(?:number|no\.?|#)?[ \t]*:[ \t]*(?P<v>\S[^\n]*?)[ \t\r]*$",
    re.IGNORECASE | re.MULTILINE,
)
# "PO"/"P.O."/"Purchase Order" as a standalone term, anywhere, any case; never "PO Box".
_PO_TERM = r"(?<![A-Za-z])(?:P\.?O\.?|Purchase[ \t]+Order)(?![A-Za-z])"
_PO_MENTION = re.compile(_PO_TERM + r"(?![ \t.]*box\b)", re.IGNORECASE)
_PO_TOKEN = re.compile(r"(?<![A-Za-z])P\.?O\.?[ \t#-]*[A-Za-z0-9-]*\d+\b", re.IGNORECASE)
_PO_LABEL = re.compile(
    _PO_TERM + r"(?:[ \t]*(?:Number|No\.?|#))?[ \t]*[:#]?[ \t]*"
    r"(?P<v>(?=[A-Za-z0-9._/#-]*\d)[A-Za-z0-9][A-Za-z0-9._/#-]*)",
    re.IGNORECASE,
)


SUPPORTED_CURRENCY = "USD"  # mock single-currency rails
_CURRENCY_CODES = ("USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "CNY", "INR")
_CURRENCY_SYMBOLS = {"€": "EUR", "£": "GBP", "¥": "JPY"}
_CURRENCY_CODE = re.compile(r"(?<![A-Za-z])(" + "|".join(_CURRENCY_CODES) + r")(?![A-Za-z])")
_DOLLAR = re.compile(r"(?<![A-Za-z])\$")  # plain "$" only; "C$", "A$" are not USD


def detect_currency(text: str) -> str | None:
    """The single currency the text uses, or None if none or several are found."""
    found = {m.group(1) for m in _CURRENCY_CODE.finditer(text)}
    found |= {code for sym, code in _CURRENCY_SYMBOLS.items() if sym in text}
    if _DOLLAR.search(text):
        found.add("USD")
    return found.pop() if len(found) == 1 else None


def _currency_problem(currency: str, text: str) -> str | None:
    detected = detect_currency(text)
    if detected is None:
        return "cannot be determined unambiguously from source text"
    if currency.strip().upper() != detected:
        return f"does not match the source text currency {detected}"
    if detected != SUPPORTED_CURRENCY:
        return f"{detected} is not supported (only {SUPPORTED_CURRENCY})"
    return None


def _norm(value: str) -> str:
    return " ".join(value.split()).casefold()


def _norm_po(value: str) -> str:
    return "".join(value.split()).casefold()


def labelled_invoice_numbers(text: str) -> set[str]:
    """Normalized values of 'Invoice Number:' style lines in the text."""
    return {_norm(m["v"]) for m in _INVOICE_LABEL.finditer(text)}


def po_references(text: str) -> set[str]:
    """Normalized PO references: PO-like tokens plus labelled PO / Purchase Order lines."""
    refs = {_norm_po(m.group(0)) for m in _PO_TOKEN.finditer(text)}
    refs |= {_norm_po(m["v"].rstrip(".,;")) for m in _PO_LABEL.finditer(text)}
    return refs


def _invoice_number_problem(number: str, text: str) -> str | None:
    labelled = labelled_invoice_numbers(text)
    if not number:
        return "is empty"
    if labelled:
        if len(labelled) > 1:
            return "is ambiguous: the source text labels several invoice numbers"
        if _norm(number) not in labelled:
            return "does not match the labelled invoice number in source text"
        return None
    if not _token_present(number, text):
        return "not found in source text"
    return None


def _po_number_problem(po_number: str | None, text: str) -> str | None:
    po = (po_number or "").strip()
    refs = po_references(text)
    if po:
        if not _token_present(po, text):
            return "not found in source text"
        if refs and _norm_po(po) not in refs:
            return "is not one of the PO references in source text"
        return None
    if refs or _PO_MENTION.search(text):
        return "is missing but the source text references a purchase order"
    return None


def find_extraction_problems(invoice: Invoice) -> list[str]:
    """Return one problem per field not verified against raw_text; [] means verified."""
    text = invoice.raw_text
    problems: list[str] = []

    number = invoice.invoice_number.strip()
    why = _invoice_number_problem(number, text)
    if why:
        problems.append(f"invoice_number {invoice.invoice_number!r} {why}")
    why = _po_number_problem(invoice.po_number, text)
    if why:
        problems.append(f"po_number {invoice.po_number or ''!r} {why}")
    if not invoice.vendor_name.strip() or invoice.vendor_name.lower() not in text.lower():
        problems.append(f"vendor_name {invoice.vendor_name!r} not found in source text")
    if not _account_present(invoice.bank_account, text):
        problems.append(f"bank_account {invoice.bank_account!r} not found in source text")
    if invoice.amount not in _numeric_tokens(text):
        problems.append(f"amount {invoice.amount} not found in source text")
    why = _currency_problem(invoice.currency, text)
    if why:
        problems.append(f"currency {invoice.currency!r} {why}")
    return problems
