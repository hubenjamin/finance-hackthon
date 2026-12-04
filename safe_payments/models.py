from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import IntEnum
from typing import Iterable


class Verdict(IntEnum):
    APPROVE = 0
    ESCALATE = 1
    BLOCK = 2


@dataclass(frozen=True)
class Invoice:
    invoice_number: str
    vendor_name: str
    amount: Decimal
    currency: str
    bank_account: str
    po_number: str | None
    raw_text: str


@dataclass(frozen=True)
class Vendor:
    name: str
    bank_account: str


@dataclass(frozen=True)
class RuleResult:
    rule: str
    verdict: Verdict
    reason: str


@dataclass(frozen=True)
class PolicyDecision:
    verdict: Verdict
    results: tuple[RuleResult, ...]

    @classmethod
    def from_results(cls, results: Iterable[RuleResult]) -> PolicyDecision:
        rs = tuple(results)
        verdict = max((r.verdict for r in rs), default=Verdict.APPROVE)
        return cls(verdict=verdict, results=rs)


@dataclass(frozen=True)
class ApprovalToken:
    token_id: str
    invoice_number: str
    payee: str
    bank_account: str
    amount: Decimal
    source: str  # "policy" or "human"


class PaymentRefused(Exception):
    pass
