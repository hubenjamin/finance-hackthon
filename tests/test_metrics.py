import json
from decimal import Decimal

from safe_payments import metrics as m


class _Meta:
    def __init__(self, prompt, candidates):
        self.prompt_token_count = prompt
        self.candidates_token_count = candidates


class _Event:
    def __init__(self, prompt=None, candidates=None, calls=0, meta=True):
        self.usage_metadata = _Meta(prompt, candidates) if meta else None
        self._calls = calls

    def get_function_calls(self):
        return [object()] * self._calls


def test_usage_from_events_sums_tokens_calls_and_tools():
    events = [_Event(100, 20), _Event(150, 30), _Event(meta=False, calls=2)]
    assert m.usage_from_events(events) == m.Usage(
        llm_calls=2, input_tokens=250, output_tokens=50, tool_calls=2)


def test_usage_without_metadata_is_counted_as_unknown_not_crashed():
    u = m.usage_from_events([_Event(None, None), object()])
    assert u.llm_calls == 1 and u.input_tokens == 0 and u.output_tokens == 0
    assert u.calls_without_usage == 1


def _item(file="a.txt", secs=1.0, usage=None, verdict="APPROVE", status="PAID", problems=0,
          error=None):
    return m.InvoiceMetrics(file, secs, usage or m.Usage(), verdict, status, problems, error)


def test_summarize_rates_latency_and_tokens():
    items = [
        _item("a", 1.0, m.Usage(2, 100, 10, 3), "APPROVE", "PAID"),
        _item("b", 2.0, m.Usage(4, 300, 30, 5), "ESCALATE", "PAID", problems=1),
        _item("c", 3.0, m.Usage(0, 0, 0, 0), "BLOCK", "BLOCKED"),
        _item("d", 10.0, m.Usage(2, 100, 20, 2), "BLOCK", "ERROR"),
    ]
    s = m.summarize(items)
    assert s["n"] == 4
    assert s["escalation_rate"] == 0.25 and s["block_rate"] == 0.5
    assert s["error_rate"] == 0.25 and s["extraction_problem_rate"] == 0.25
    assert s["statuses"] == {"PAID": 2, "BLOCKED": 1, "ERROR": 1}
    assert s["verdicts"] == {"APPROVE": 1, "ESCALATE": 1, "BLOCK": 2}
    assert s["latency"] == {"avg": 4.0, "p50": 2.0, "p95": 10.0, "max": 10.0}
    t = s["tokens"]
    assert t["input_total"] == 500 and t["output_total"] == 60
    assert t["input_avg"] == 125.0 and t["output_avg"] == 15.0
    assert t["llm_calls_avg"] == 2.0 and t["tool_calls_avg"] == 2.5
    assert t["calls_without_usage"] == 0
    assert s["cost"] is None


def test_summarize_empty_and_single_item_do_not_divide_by_zero():
    s = m.summarize([])
    assert s["n"] == 0 and s["cost"] is None
    assert s["latency"] == {"avg": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    assert s["escalation_rate"] == 0.0 and s["tokens"]["input_avg"] == 0.0
    one = m.summarize([_item(secs=2.5)])["latency"]
    assert one["p50"] == one["p95"] == one["max"] == one["avg"] == 2.5


def test_cost_uses_decimal_prices_per_million_tokens():
    items = [_item(usage=m.Usage(1, 1_000_000, 500_000, 0))]
    s = m.summarize(items, Decimal("3"), Decimal("15"))
    assert s["cost"]["per_invoice"] == Decimal("10.5")
    assert s["cost"]["per_million"] == Decimal("10500000")
    assert m.summarize(items, Decimal("3"), None)["cost"] is None
    assert m.summarize(items)["cost"] is None


def test_project_capacity_and_cost():
    s = m.summarize([_item(secs=10.0, usage=m.Usage(1, 1000, 100, 2))],
                    Decimal("3"), Decimal("15"))
    p = m.project(s, 864_000)
    assert p["per_second"] == 10.0 and p["concurrency_needed"] == 100
    assert p["tokens_per_day"] == 950_400_000
    assert p["cost_per_day"] == Decimal("3888")
    zero = m.project(s, 0)
    assert zero["concurrency_needed"] == 0 and zero["cost_per_day"] == Decimal("0")
    assert m.project(m.summarize([_item(secs=10.0)]), 864_000)["cost_per_day"] is None


def test_format_report_warnings_and_assumptions():
    s = m.summarize([_item(secs=2.0, usage=m.Usage(2, 500, 50, 3))])
    text = m.format_report(s, m.project(s, 100_000), paced=True)
    assert "pacing" in text.lower()
    assert "--price-in" in text  # no prices given
    assert "100,000" in text and "concurrency" in text.lower()
    s2 = m.summarize([_item(usage=m.Usage(1, 0, 0, 0, 2))])
    assert "unknown" in m.format_report(s2).lower()
    assert "pacing" not in m.format_report(s).lower()


def test_to_json_round_trips_and_leaks_nothing():
    items = [_item("01_clean.txt", 1.5, m.Usage(2, 400, 40, 3), "APPROVE", "PAID")]
    s = m.summarize(items, Decimal("3"), Decimal("15"))
    text = m.to_json(s, m.project(s, 1000), items)
    data = json.loads(text)
    assert set(data) == {"summary", "projection", "per_invoice"}
    assert data["per_invoice"][0]["file"] == "01_clean.txt"
    assert isinstance(data["summary"]["cost"]["per_invoice"], str)
    for secret in ("Acme Supplies", "GB29NWBK60161331926819", "Amount Due"):
        assert secret not in text
    assert json.loads(m.to_json(s, None, items))["projection"] is None
