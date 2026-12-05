"""Run metrics for sizing the agent: latency, LLM calls, tokens, tool calls, outcome rates.

Pure and offline. Nothing here touches a decision: it only summarizes numbers the demo
collected beside its rows. Output carries file names and numbers only, never invoice
text, vendor names, bank accounts or keys. Money is Decimal; prices are USD per million
tokens and are always supplied by the caller (never hardcoded).
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Iterable, Sequence

SECONDS_PER_DAY = 86_400
MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Usage:
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    calls_without_usage: int = 0  # LLM calls whose token counts the provider did not report


@dataclass(frozen=True)
class InvoiceMetrics:
    file: str
    wall_seconds: float
    usage: Usage
    verdict: str
    status: str
    extraction_problems: int = 0
    error: str | None = None


def _function_calls(event) -> int:
    get_calls = getattr(event, "get_function_calls", None)
    if not callable(get_calls):
        return 0
    try:
        return len(get_calls() or [])
    except Exception:  # an odd event must never break a run
        return 0


def _is_model_response(event, tool_calls: int) -> bool:
    """A finished model turn: not a user message, not a streaming chunk, authored by the
    model (role "model") or carrying function calls. Function-response events do not count."""
    if getattr(event, "partial", False) or getattr(event, "author", "user") == "user":
        return False
    role = getattr(getattr(event, "content", None), "role", None)
    return role == "model" or tool_calls > 0


def usage_from_events(events: Iterable) -> Usage:
    """Sum LLM calls, tokens and tool calls over the ADK events of one invoice.

    Every model response is an LLM call, even when the provider reported no usage for it
    (e.g. a proxy that drops it): such a call is counted in `calls_without_usage` so cost
    is never silently treated as zero."""
    calls = tokens_in = tokens_out = tools = unknown = 0
    for event in events:
        n_tools = _function_calls(event)
        tools += n_tools
        meta = getattr(event, "usage_metadata", None)
        if meta is None and not _is_model_response(event, n_tools):
            continue
        calls += 1
        prompt = getattr(meta, "prompt_token_count", None)
        candidates = getattr(meta, "candidates_token_count", None)
        if prompt is None or candidates is None:
            unknown += 1
        tokens_in += prompt or 0
        tokens_out += candidates or 0
    return Usage(calls, tokens_in, tokens_out, tools, unknown)


def _percentile(sorted_values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile; 0.0 for no data."""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(pct / 100 * len(sorted_values)))
    return float(sorted_values[min(rank, len(sorted_values)) - 1])


def summarize(items: Sequence[InvoiceMetrics], price_in: Decimal | None = None,
              price_out: Decimal | None = None) -> dict:
    n = len(items)

    def rate(count: int) -> float:
        return count / n if n else 0.0

    def avg(total: float) -> float:
        return total / n if n else 0.0

    statuses: dict[str, int] = {}
    verdicts: dict[str, int] = {}
    for it in items:
        statuses[it.status] = statuses.get(it.status, 0) + 1
        verdicts[it.verdict] = verdicts.get(it.verdict, 0) + 1
    latencies = sorted(it.wall_seconds for it in items)
    in_total = sum(it.usage.input_tokens for it in items)
    out_total = sum(it.usage.output_tokens for it in items)
    cost = None
    if n and price_in is not None and price_out is not None:
        per_invoice = ((Decimal(in_total) * price_in + Decimal(out_total) * price_out)
                       / MILLION / Decimal(n))
        cost = {"per_invoice": per_invoice, "per_million": per_invoice * MILLION}
    return {
        "n": n,
        "statuses": statuses,
        "verdicts": verdicts,
        "escalation_rate": rate(verdicts.get("ESCALATE", 0)),
        "block_rate": rate(verdicts.get("BLOCK", 0)),
        "error_rate": rate(statuses.get("ERROR", 0)),
        "extraction_problem_rate": rate(sum(1 for it in items if it.extraction_problems > 0)),
        "latency": {"avg": avg(sum(latencies)), "p50": _percentile(latencies, 50),
                    "p95": _percentile(latencies, 95),
                    "max": float(latencies[-1]) if latencies else 0.0},
        "tokens": {
            "input_total": in_total, "output_total": out_total,
            "input_avg": avg(in_total), "output_avg": avg(out_total),
            "llm_calls_avg": avg(sum(it.usage.llm_calls for it in items)),
            "tool_calls_avg": avg(sum(it.usage.tool_calls for it in items)),
            "calls_without_usage": sum(it.usage.calls_without_usage for it in items),
        },
        "cost": cost,
    }


def project(summary: dict, invoices_per_day: int) -> dict:
    """Extrapolate the sample to a daily volume (steady load, no retries)."""
    per_second = invoices_per_day / SECONDS_PER_DAY
    latency = summary["latency"]["avg"]
    tokens = summary["tokens"]
    cost = summary.get("cost")
    return {
        "invoices_per_day": invoices_per_day,
        "per_second": per_second,
        "concurrency_needed": math.ceil(round(per_second * latency, 9)) if latency else 0,
        "tokens_per_day": int(round((tokens["input_avg"] + tokens["output_avg"])
                                    * invoices_per_day)),
        "cost_per_day": cost["per_invoice"] * invoices_per_day if cost else None,
    }


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def format_report(summary: dict, projection: dict | None = None, paced: bool = False,
                  awaited: bool = False) -> str:
    lat, tok = summary["latency"], summary["tokens"]
    lines = [f"Run metrics ({summary['n']} invoices)"]
    if paced:
        lines.append("WARNING: latency includes --pace pacing delays; rerun without --show, "
                     "or with --pace 0, for clean numbers.")
    if awaited:
        lines.append("WARNING: latency includes time spent waiting at the approval prompt; "
                     "rerun with --auto-approve for clean numbers.")
    lines.append("  outcomes: " + (", ".join(f"{k} {v}" for k, v in summary["statuses"].items())
                                   or "none"))
    lines.append(f"  rates: escalation {_pct(summary['escalation_rate'])}, "
                 f"block {_pct(summary['block_rate'])}, "
                 f"extraction problems {_pct(summary['extraction_problem_rate'])}, "
                 f"errors {_pct(summary['error_rate'])}")
    lines.append(f"  latency per invoice: avg {lat['avg']:.2f}s, p50 {lat['p50']:.2f}s, "
                 f"p95 {lat['p95']:.2f}s, max {lat['max']:.2f}s")
    lines.append(f"  per invoice: {tok['llm_calls_avg']:.1f} LLM calls, "
                 f"{tok['tool_calls_avg']:.1f} tool calls, "
                 f"{tok['input_avg']:.0f} input + {tok['output_avg']:.0f} output tokens")
    if tok["calls_without_usage"]:
        lines.append(f"  usage unknown for {tok['calls_without_usage']} LLM call(s): "
                     f"token and cost figures are lower bounds")
    cost = summary.get("cost")
    if cost is None:
        lines.append("  cost: needs --price-in and --price-out (USD per million tokens)")
    else:
        lines.append(f"  cost: ${cost['per_invoice']:.4f} per invoice, "
                     f"${cost['per_million']:,.0f} per million invoices")
    if projection is not None:
        lines.append(f"Projection at {projection['invoices_per_day']:,} invoices/day "
                     f"({projection['per_second']:.2f}/s):")
        lines.append(f"  concurrency needed: {projection['concurrency_needed']} "
                     f"(arrival rate x average latency)")
        lines.append(f"  tokens per day: {projection['tokens_per_day']:,}")
        if projection["cost_per_day"] is not None:
            lines.append(f"  cost per day: ${projection['cost_per_day']:,.2f}")
        lines.append("  assumes the sample's average latency and token use, steady load, "
                     "no retries or rate-limit waits")
    return "\n".join(lines)


def to_json(summary: dict, projection: dict | None, items: Sequence[InvoiceMetrics]) -> str:
    per_invoice = [{"file": it.file, "wall_seconds": it.wall_seconds, "usage": asdict(it.usage),
                    "verdict": it.verdict, "status": it.status,
                    "extraction_problems": it.extraction_problems, "error": it.error}
                   for it in items]
    return json.dumps({"summary": summary, "projection": projection,
                       "per_invoice": per_invoice}, indent=2, default=str)
