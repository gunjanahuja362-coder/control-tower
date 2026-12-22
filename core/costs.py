"""Cost of every paid API call, grouped by run (Session 5: show cost per run and per API call).

Claude prices are USD per million tokens, from platform.claude.com/docs/en/about-claude/pricing
(checked 23 Dec 2026): Sonnet 5.5 $2 in / $10 out; Haiku 5.5 $0.10 in / $0.50 out (prompts up to 100k).
The token counts come from the API's own `usage` field, so the cost is measured, not estimated.
Hunter.io bills in plan credits; HUNTER_USD_PER_LOOKUP (default 0: the free plan) turns a lookup into USD.
"""
import datetime
import json
import os
import threading
import urllib.request
import uuid

PRICES = {  # model: (input, output) USD per million tokens
    "claude-sonnet-5-5": (2.0, 10.0), "claude-sonnet-5-6": (2.0, 10.0), "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50), "claude-opus-5-5": (4.0, 20.0), "claude-opus-5-6": (4.0, 20.0),
}
STORE = None            # set by app.make_server; with no store, calls are not recorded (tests, evals)
_ctx = threading.local()  # the run this thread's calls belong to


def set_run(run_id, label):
    _ctx.run, _ctx.label = run_id, label


def clear_run():
    _ctx.run = _ctx.label = None


def current():
    return getattr(_ctx, "run", None), getattr(_ctx, "label", None)


def claude_usd(model, usage):
    pin, pout = PRICES.get(model, (None, None))
    if pin is None:
        return None
    cached_read = usage.get("cache_read_input_tokens") or 0
    cached_write = usage.get("cache_creation_input_tokens") or 0
    return round(((usage.get("input_tokens") or 0) * pin + cached_write * pin * 1.25 + cached_read * pin * 0.05
                  + (usage.get("output_tokens") or 0) * pout) / 1e6, 6)


def record(kind, model, usd, tokens_in=0, tokens_out=0, note="", run=None, label=None):
    if STORE is None:
        return None
    rid, rlabel = current()
    row = {"id": uuid.uuid4().hex[:12], "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
           "kind": kind, "model": model, "usd": usd, "in": tokens_in, "out": tokens_out, "note": note[:120],
           "run": run or rid or "agent", "run_label": label or rlabel or "Agent (replies, follow-ups)"}
    try:
        STORE.put("costs", row["id"], row)
    except Exception:
        pass  # a cost record must never break the call it measures
    return row


def claude(payload, kind, timeout=45, note=""):
    """POST to the Messages API, record tokens and USD, return the reply text."""
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(payload).encode(),
                                 headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"],
                                          "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        body = json.load(res)
    usage = body.get("usage") or {}
    model = body.get("model") or payload["model"]
    record(kind, model, claude_usd(payload["model"], usage),
           (usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
           + (usage.get("cache_creation_input_tokens") or 0), usage.get("output_tokens") or 0, note)
    return "".join(b.get("text", "") for b in body["content"])


def hunter(domain):
    usd = float(os.getenv("HUNTER_USD_PER_LOOKUP", "0") or 0)
    record("hunter lookup", "hunter.io", usd, note=domain)


def summary(rows, recent=25):
    """Totals by run and by kind, plus the most recent calls."""
    rows = sorted(rows, key=lambda r: r["at"])
    runs = {}
    for r in rows:
        g = runs.setdefault(r["run"], {"run": r["run"], "label": r["run_label"], "first": r["at"], "calls": 0,
                                       "usd": 0.0, "by_kind": {}})
        g["calls"] += 1
        g["usd"] += r["usd"] or 0
        k = g["by_kind"].setdefault(r["kind"], {"calls": 0, "usd": 0.0})
        k["calls"] += 1
        k["usd"] += r["usd"] or 0
        g["last"] = r["at"]
    out = sorted(runs.values(), key=lambda g: g["last"], reverse=True)
    for g in out:
        g["usd"] = round(g["usd"], 4)
        for k in g["by_kind"].values():
            k["usd"] = round(k["usd"], 4)
    claude_calls = [r for r in rows if r["model"] != "hunter.io" and r["usd"] is not None]
    return {"runs": out, "calls": list(reversed(rows[-recent:])), "total_usd": round(sum(r["usd"] or 0 for r in rows), 4),
            "total_calls": len(rows),
            "avg_claude_usd": round(sum(r["usd"] for r in claude_calls) / len(claude_calls), 5) if claude_calls else None,
            "prices": PRICES, "hunter_usd": float(os.getenv("HUNTER_USD_PER_LOOKUP", "0") or 0)}
