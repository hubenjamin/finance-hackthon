import json
from decimal import Decimal
from enum import Enum

import pytest

from safe_payments.audit import AuditLog


@pytest.mark.parametrize("key", ["event", "ts", "prev_hash", "hash"])
def test_reserved_keys_rejected(key):
    log = AuditLog()
    with pytest.raises(ValueError):
        log.append("evt", **{key: "forged"})
    assert log.entries() == []


def _three(log):
    for i in range(3):
        log.append("evt", n=i)


def test_append_chains_hashes(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    e1 = log.append("one", a=1)
    e2 = log.append("two", b=2)
    assert e1["prev_hash"] == "0" * 64
    assert e2["prev_hash"] == e1["hash"]
    assert log.verify() is True


def test_verify_detects_tampering(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    _three(log)
    lines = p.read_text().splitlines()
    first = json.loads(lines[0])
    first["n"] = 99
    lines[0] = json.dumps(first)
    p.write_text("\n".join(lines) + "\n")
    assert log.verify() is False


def test_verify_detects_deleted_entry(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    _three(log)
    lines = p.read_text().splitlines()
    del lines[1]
    p.write_text("\n".join(lines) + "\n")
    assert log.verify() is False


def test_persists_to_jsonl(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    _three(log)
    lines = p.read_text().splitlines()
    assert len(lines) == 3
    assert all(isinstance(json.loads(line), dict) for line in lines)


def test_in_memory_and_serialization():
    class C(Enum):
        X = "x"

    log = AuditLog()
    e = log.append("m", amount=Decimal("1.50"), c=C.X)
    assert e["amount"] == "1.50" and e["c"] == "x"
    assert log.entries()[0]["hash"] == e["hash"]
    assert log.verify() is True
    log.entries()[0]["amount"] = "9"  # entries() returns copies
    assert log.verify() is True
