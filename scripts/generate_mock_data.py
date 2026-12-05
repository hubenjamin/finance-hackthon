"""Seeded generator for the 50-invoice mock data set.

Run `python3 scripts/generate_mock_data.py` from the repo root to rewrite
data/vendors.json, data/purchase_orders.json, data/expected_outcomes.json and
data/invoices/06..50_*.txt. Invoices 01-05 are hand-written and never touched.
The output is deterministic (seed 2026) and committed; a test checks it has not drifted.
"""
from __future__ import annotations

import json
import random
from decimal import Decimal
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
SEED = 2026
LEDGER = Decimal("100000.00")
LIMIT = Decimal("5000.00")

# Vendors: the two original ones first, then eight new ones (distinct, shape-valid IBANs).
VENDORS = [
    ("Acme Supplies", "GB29NWBK60161331926819"),
    ("Globex Services", "DE89370400440532013000"),
    ("Umbrella Logistics", "GB82WEST12345698765432"),
    ("Hooli Cloud Services", "FR1420041010050500013M02606"),
    ("Stark Industrial", "NL91ABNA0417164300"),
    ("Wayne Freight", "IT60X0542811101000000123456"),
    ("Wonka Confectionery", "ES9121000418450200051332"),
    ("Soylent Foods", "BE68539007547034"),
    ("Cyberdyne Systems", "CH9300762011623852957"),
    ("Tyrell Components", "DK5000400440116243"),
]
UNKNOWN_VENDORS = [
    ("Pied Piper Inc", "US00PIEDPIPER000000001"),
    ("Vandelay Industries", "US00VANDELAY000000001"),
    ("Dunder Mifflin Paper", "US00DUNDERMIFFLIN00001"),
]
# Purchase orders: PO-7001 is original; 7002-7009 match clean_po invoices; 7010-7011 are
# deliberately wrong for the po_mismatch invoices; 7012 is spare.
PO_BASE = {"PO-7001": "1250.00"}
PO_MISMATCH_PO_AMOUNT = {"PO-7010": "1800.00", "PO-7011": "950.00"}
PO_SPARE = {"PO-7012": "2500.00"}

# The five hand-written invoices (01-05): extraction fields and expected outcome.
_ACME, _GLOBEX = VENDORS[0], VENDORS[1]


def _entry(file, vendor, number, amount, account, po, verdict, approve, status, rules,
           currency="USD"):
    return {"file": file,
            "fields": {"vendor_name": vendor, "invoice_number": number, "amount": amount,
                       "currency": currency, "bank_account": account, "po_number": po},
            "verdict": verdict, "approve": approve, "status": status,
            "rules": list(rules)}


FIRST_FIVE = [
    _entry("01_clean.txt", "Acme Supplies", "INV-1001", "1250.00", _ACME[1], "PO-7001",
           "APPROVE", True, "PAID", []),
    _entry("02_over_limit.txt", "Globex Services", "INV-2001", "12500.00", _GLOBEX[1], "",
           "ESCALATE", True, "PAID", ["over_limit"]),
    _entry("03_duplicate.txt", "Acme Supplies", "INV-1001", "1250.00", _ACME[1], "PO-7001",
           "BLOCK", True, "BLOCKED", ["duplicate"]),
    _entry("04_changed_bank.txt", "Acme Supplies", "INV-1003", "900.00",
           "GB00FAKE00000000000001", "", "BLOCK", True, "BLOCKED", ["bank_details"]),
    _entry("05_unknown_vendor.txt", "Initech LLC", "INV-5001", "300.00",
           "US00INITECH000000000001", "", "BLOCK", True, "BLOCKED", ["unknown_vendor"]),
]

# Kind -> (file slug, verdict, scripted approver answer, final status, rules that fire)
KINDS = {
    "clean": ("clean", "APPROVE", True, "PAID", []),
    "clean_po": ("clean_po", "APPROVE", True, "PAID", []),
    "boundary": ("at_limit", "APPROVE", True, "PAID", []),
    "over_ok": ("over_limit_approved", "ESCALATE", True, "PAID", ["over_limit"]),
    "over_rej": ("over_limit_rejected", "ESCALATE", False, "REJECTED", ["over_limit"]),
    "duplicate": ("duplicate", "BLOCK", True, "BLOCKED", ["duplicate"]),
    "conflict": ("amount_conflict", "BLOCK", True, "BLOCKED", ["amount_conflict"]),
    "similar_ok": ("similar_amount_approved", "ESCALATE", True, "PAID", ["similar_amount"]),
    "similar_rej": ("similar_amount_rejected", "ESCALATE", False, "REJECTED", ["similar_amount"]),
    "bank": ("changed_bank", "BLOCK", True, "BLOCKED", ["bank_details"]),
    "unknown": ("unknown_vendor", "BLOCK", True, "BLOCKED", ["unknown_vendor"]),
    "po_mis_ok": ("po_mismatch_approved", "ESCALATE", True, "PAID", ["po_mismatch"]),
    "po_mis_rej": ("po_mismatch_rejected", "ESCALATE", False, "REJECTED", ["po_mismatch"]),
    "eur": ("eur", "BLOCK", True, "BLOCKED", ["extraction"]),
}

# File order for invoices 06..50 (45 invoices). Duplicates, conflicts and similar-amount
# invoices come after earlier paid invoices they depend on.
ORDER = (
    "clean clean_po clean over_ok clean_po "
    "clean unknown clean_po over_rej clean "
    "bank clean_po boundary clean duplicate "
    "clean_po eur over_ok clean clean_po "
    "similar_ok bank clean over_rej clean_po "
    "unknown po_mis_ok duplicate clean over_ok "
    "conflict eur clean_po clean bank "
    "similar_rej over_ok clean unknown po_mis_rej "
    "duplicate clean clean over_ok over_rej"
).split()

# Amount ranges (whole currency units) keep the total of all payments under the ledger.
RANGES = {"clean": (300, 1200), "clean_po": (400, 1600), "over": (5500, 8000),
          "small": (300, 1200), "mismatch": (900, 2000), "eur": (500, 3000)}


# Label used for the Nth (1-based) clean_po invoice; exercises PO-reference formats.
PO_LABELS = {2: "P.O. Number", 5: "Purchase Order"}


def _text(vendor, number, amount_line, account, po, po_label="PO Number"):
    lines = ["INVOICE", f"Vendor: {vendor}", f"Invoice Number: {number}",
             f"Amount Due: {amount_line}", f"Bank Account: {account}"]
    if po:
        lines.append(f"{po_label}: {po}")
    return "\n".join(lines) + "\n"


def _usd(amount: Decimal) -> str:
    return f"${amount:,.2f}"


def build() -> dict[str, str]:
    """Relative path under data/ -> content, for every generated file (never 01-05)."""
    assert len(ORDER) == 45
    counts = {k: ORDER.count(k) for k in KINDS}
    assert counts == {"clean": 12, "clean_po": 8, "boundary": 1, "over_ok": 5, "over_rej": 3,
                      "duplicate": 3, "conflict": 1, "similar_ok": 1, "similar_rej": 1,
                      "bank": 3, "unknown": 3, "po_mis_ok": 1, "po_mis_rej": 1, "eur": 2}, counts
    rng = random.Random(SEED)
    files: dict[str, str] = {}
    manifest = list(FIRST_FIVE)
    used: dict[str, set[Decimal]] = {}  # per vendor: amounts already in use
    for e in FIRST_FIVE:
        used.setdefault(e["fields"]["vendor_name"], set()).add(Decimal(e["fields"]["amount"]))
    paid = [e for e in FIRST_FIVE if e["status"] == "PAID"]
    po_amounts = dict(PO_BASE)
    clean_po_pool = [f"PO-70{n:02d}" for n in range(2, 10)]  # 7002..7009
    mismatch_pool = list(PO_MISMATCH_PO_AMOUNT)
    unknown_pool = list(UNKNOWN_VENDORS)
    fake_n = 0
    clean_po_seen = 0

    def fresh_amount(vendor: str, kind: str) -> Decimal:
        lo, hi = RANGES[kind]
        while True:
            amount = Decimal(rng.randrange(lo * 100, hi * 100 + 1)).scaleb(-2)
            if amount not in used.setdefault(vendor, set()) and amount != LIMIT:
                used[vendor].add(amount)
                return amount

    def pick_vendor():
        return VENDORS[rng.randrange(len(VENDORS))]

    def repeatable():
        return [e for e in paid if e["file"][:2] != "02" and e["fields"]["amount"] != "12500.00"
                and Decimal(e["fields"]["amount"]) <= LIMIT]

    for index, kind in enumerate(ORDER, start=6):
        slug, verdict, approve, status, rules = KINDS[kind]
        number = f"INV-{3000 + index}"
        po = ""
        po_label = "PO Number"
        currency = "USD"
        amount_line = None
        if kind in ("clean", "boundary", "over_ok", "over_rej"):
            vendor, account = pick_vendor()
            if kind == "boundary":
                amount = LIMIT
                used.setdefault(vendor, set()).add(amount)
            else:
                amount = fresh_amount(vendor, "over" if kind.startswith("over") else "clean")
        elif kind == "clean_po":
            vendor, account = pick_vendor()
            po = clean_po_pool.pop(0)
            clean_po_seen += 1
            po_label = PO_LABELS.get(clean_po_seen, po_label)
            amount = fresh_amount(vendor, "clean_po")
            po_amounts[po] = f"{amount:.2f}"
        elif kind in ("po_mis_ok", "po_mis_rej"):
            vendor, account = pick_vendor()
            po = mismatch_pool.pop(0)
            amount = fresh_amount(vendor, "mismatch")
            if str(amount) == PO_MISMATCH_PO_AMOUNT[po]:
                raise AssertionError("PO-mismatch amount accidentally equals the PO amount")
            po_amounts[po] = PO_MISMATCH_PO_AMOUNT[po]
        elif kind == "bank":
            vendor, _ = pick_vendor()
            fake_n += 1
            account = f"XX00FAKE{fake_n:012d}"
            amount = fresh_amount(vendor, "small")
        elif kind == "unknown":
            vendor, account = unknown_pool.pop(0)
            amount = fresh_amount(vendor, "small")
        elif kind == "eur":
            vendor, account = pick_vendor()
            amount = fresh_amount(vendor, "eur")
            currency = "EUR"
            amount_line = f"EUR {amount:,.2f}"
        elif kind == "duplicate":
            src = rng.choice(repeatable())["fields"]
            vendor, account, amount = src["vendor_name"], src["bank_account"], Decimal(src["amount"])
            number, po = src["invoice_number"], src["po_number"]
        elif kind == "conflict":
            src = rng.choice(repeatable())["fields"]
            vendor, account = src["vendor_name"], src["bank_account"]
            number = src["invoice_number"]
            amount = fresh_amount(vendor, "small")
        else:  # similar_ok / similar_rej: same vendor and amount as an earlier paid invoice
            src = rng.choice(repeatable())["fields"]
            vendor, account, amount = src["vendor_name"], src["bank_account"], Decimal(src["amount"])
        file = f"{index:02d}_{slug}.txt"
        files[f"invoices/{file}"] = _text(
            vendor, number, amount_line or _usd(amount), account, po, po_label)
        entry = _entry(file, vendor, number, f"{amount:.2f}", account, po,
                       verdict, approve, status, rules, currency)
        manifest.append(entry)
        if status == "PAID":
            paid.append(entry)

    assert len(manifest) == 50
    total = sum(Decimal(e["fields"]["amount"]) for e in manifest if e["status"] == "PAID")
    assert total <= LEDGER, f"expected payments {total} exceed the ledger {LEDGER}"

    po_amounts.update(PO_SPARE)
    files["vendors.json"] = "[\n" + ",\n".join(
        "  " + json.dumps({"name": n, "bank_account": a}) for n, a in VENDORS) + "\n]\n"
    files["purchase_orders.json"] = json.dumps(dict(sorted(po_amounts.items())), indent=2) + "\n"
    files["expected_outcomes.json"] = json.dumps(manifest, indent=2) + "\n"
    return files


def main() -> None:
    (DATA / "invoices").mkdir(parents=True, exist_ok=True)
    for rel, content in build().items():
        (DATA / rel).write_text(content)


if __name__ == "__main__":
    main()
