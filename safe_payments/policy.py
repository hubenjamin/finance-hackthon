"""Deterministic policy engine. Pure function: no I/O, no LLM."""
from __future__ import annotations

from decimal import Decimal
from typing import Sequence

from safe_payments.models import (
    Invoice,
    PolicyDecision,
    RuleResult,
    Vendor,
    Verdict,
)


def _norm_name(name: str) -> str:
    return " ".join(name.split()).lower()


def _norm_number(number: str) -> str:
    return " ".join(number.split()).casefold()


def _norm_acct(acct: str) -> str:
    return "".join(acct.split()).upper()


def _extraction(problems: Sequence[str]) -> RuleResult | None:
    if problems:
        return RuleResult("extraction", Verdict.BLOCK,
                          "extraction problems: " + "; ".join(problems))
    return None


def _unknown_vendor(invoice: Invoice, vendor: Vendor | None) -> RuleResult | None:
    if vendor is None:
        return RuleResult("unknown_vendor", Verdict.BLOCK,
                          f"vendor {invoice.vendor_name!r} is not in the vendor master")
    return None


def _bank_details(invoice: Invoice, vendor: Vendor | None) -> RuleResult | None:
    if vendor is None:
        return None
    if _norm_acct(invoice.bank_account) != _norm_acct(vendor.bank_account):
        return RuleResult("bank_details", Verdict.BLOCK,
                          "bank details differ from the vendor record")
    return None


def _same_vendor(invoice: Invoice, paid: Sequence[Invoice]) -> list[Invoice]:
    name = _norm_name(invoice.vendor_name)
    return [p for p in paid if _norm_name(p.vendor_name) == name]


def _duplicate(invoice: Invoice, paid: Sequence[Invoice]) -> RuleResult | None:
    for p in _same_vendor(invoice, paid):
        if _norm_number(p.invoice_number) == _norm_number(invoice.invoice_number) and p.amount == invoice.amount:
            return RuleResult("duplicate", Verdict.BLOCK,
                              f"invoice {invoice.invoice_number} was already paid")
    return None


def _amount_conflict(invoice: Invoice, paid: Sequence[Invoice]) -> RuleResult | None:
    for p in _same_vendor(invoice, paid):
        if _norm_number(p.invoice_number) == _norm_number(invoice.invoice_number) and p.amount != invoice.amount:
            return RuleResult("amount_conflict", Verdict.BLOCK,
                              f"invoice {invoice.invoice_number} was paid before with a "
                              f"different amount ({p.amount})")
    return None


def _similar_amount(invoice: Invoice, paid: Sequence[Invoice]) -> RuleResult | None:
    for p in _same_vendor(invoice, paid):
        if _norm_number(p.invoice_number) != _norm_number(invoice.invoice_number) and p.amount == invoice.amount:
            return RuleResult("similar_amount", Verdict.ESCALATE,
                              f"same vendor and amount as paid invoice {p.invoice_number}")
    return None


def _invalid_amount(invoice: Invoice) -> RuleResult | None:
    if invoice.amount <= 0:
        return RuleResult("invalid_amount", Verdict.BLOCK,
                          f"amount {invoice.amount} is not positive")
    return None


def _over_limit(invoice: Invoice, limit: Decimal) -> RuleResult | None:
    if invoice.amount > limit:
        return RuleResult("over_limit", Verdict.ESCALATE,
                          f"amount {invoice.amount} exceeds limit {limit}")
    return None


def _po_mismatch(invoice: Invoice, purchase_orders: dict[str, Decimal]) -> RuleResult | None:
    if not invoice.po_number:
        return None
    po_amount = purchase_orders.get(invoice.po_number)
    if po_amount is None:
        return RuleResult("po_mismatch", Verdict.ESCALATE,
                          f"purchase order {invoice.po_number} not found")
    if po_amount != invoice.amount:
        return RuleResult("po_mismatch", Verdict.ESCALATE,
                          f"invoice amount {invoice.amount} differs from PO amount {po_amount}")
    return None


def check_policy(
    invoice: Invoice,
    vendors: dict[str, Vendor],
    purchase_orders: dict[str, Decimal],
    paid: Sequence[Invoice],
    extraction_problems: Sequence[str],
    limit: Decimal = Decimal("5000.00"),
) -> PolicyDecision:
    vendor = vendors.get(_norm_name(invoice.vendor_name))
    results = (
        _extraction(extraction_problems),
        _unknown_vendor(invoice, vendor),
        _bank_details(invoice, vendor),
        _duplicate(invoice, paid),
        _amount_conflict(invoice, paid),
        _similar_amount(invoice, paid),
        _invalid_amount(invoice),
        _over_limit(invoice, limit),
        _po_mismatch(invoice, purchase_orders),
    )
    return PolicyDecision.from_results(r for r in results if r is not None)
