"""The eval harness (Session 5, slide 21): feed input -> run the agent -> check the assertion -> log
pass/fail with severity -> report by severity. Rerunnable.

    py evals/run.py                 run every case
    py evals/run.py --failed        rerun only the cases that failed last time, with FRESH data
    py evals/run.py --ids RPL-05    run named cases
    py evals/run.py --seed 7        choose the synthetic data (default: a new seed each run)

Writes evals/results.json and evals/REPORT.md. Exit code 1 if any Critical case fails (does not ship).
Reply cases use the same reader as production: Claude when ANTHROPIC_API_KEY is set, else keyword rules.
"""
import argparse
import datetime
import json
import os
import random
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("TOWER_OUTBOX", os.path.join(HERE, ".outbox"))
for k in ("GMAIL_REFRESH_TOKEN", "HUBSPOT_TOKEN", "DATABASE_URL", "PGHOST"):  # never touch real services
    os.environ.pop(k, None)

from evals.cases import CASES, OPEN, Ctx  # noqa: E402

ORDER = {"Critical": 0, "High": 1, "Low": 2}
RESULTS = os.path.join(HERE, "results.json")
REPORT = os.path.join(HERE, "REPORT.md")


def reader():
    from core import agent
    return f"Claude ({agent.MODEL})" if os.getenv("ANTHROPIC_API_KEY") else "keyword rules (no model key)"


def run(ids=None, seed=None):
    seed = seed if seed is not None else random.randrange(10 ** 6)
    out = []
    for c in CASES:
        if ids and c["id"] not in ids:
            continue
        started = time.time()
        try:
            ok, observed = c["fn"](Ctx(f"{seed}-{c['id']}"))
            ok = bool(ok)
        except Exception as e:  # a crash is a failure, with the reason recorded
            ok, observed = False, f"CRASH {type(e).__name__}: {e} | {traceback.format_exc(limit=2).splitlines()[-1]}"
        finally:
            while OPEN:
                OPEN.pop().close()
        out.append({k: c[k] for k in ("id", "area", "input", "expected", "assertion", "severity")} |
                   {"passed": ok, "observed": str(observed)[:400], "ms": round((time.time() - started) * 1000)})
    return {"at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "seed": seed,
            "reader": reader(), "results": out}


def merge(previous, rerun):
    """A rerun of failed cases replaces just those rows; the rest keep their last result."""
    by_id = {r["id"]: r for r in previous["results"]}
    for r in rerun["results"]:
        r["rerun"] = True
        by_id[r["id"]] = r
    return dict(rerun, results=sorted(by_id.values(), key=lambda r: [x["id"] for x in CASES].index(r["id"])),
                history=previous.get("history", []) + [summary(previous)])


def summary(run_):
    rs = run_["results"]
    s = {"at": run_["at"], "seed": run_["seed"], "passed": sum(r["passed"] for r in rs), "total": len(rs)}
    for sev in ORDER:
        x = [r for r in rs if r["severity"] == sev]
        s[sev] = {"passed": sum(r["passed"] for r in x), "total": len(x)}
    return s


def cell(t):
    return str(t).replace("|", "/").replace("\n", " ")


def report(run_):
    s = summary(run_)
    lines = [f"# Eval report: Sprinto Outbound Control Tower",
             "",
             f"Run {run_['at']} · seed {run_['seed']} · reply reader: {run_['reader']}",
             "",
             f"**{s['passed']} of {s['total']} passed.**  "
             + " · ".join(f"{sev}: {s[sev]['passed']}/{s[sev]['total']}" for sev in ORDER),
             "",
             "Severity (Session 5): Critical = must never happen, the system does not ship; "
             "High = counts against the pass rate; Low = logged, never blocks.",
             ""]
    findings = os.path.join(HERE, "FINDINGS.md")
    if os.path.exists(findings):
        with open(findings, encoding="utf-8") as f:
            lines += [f.read(), ""]
    failed = sorted((r for r in run_["results"] if not r["passed"]), key=lambda r: ORDER[r["severity"]])
    lines += ["## Failures, most severe first", ""]
    lines += [f"- **{r['id']}** ({r['severity']}, {r['area']}): {cell(r['input'])} · expected: {cell(r['expected'])} · "
              f"observed: `{cell(r['observed'])}`" for r in failed] or ["None."]
    lines += [""]
    for area in dict.fromkeys(r["area"] for r in run_["results"]):
        rows = [r for r in run_["results"] if r["area"] == area]
        lines += [f"## {area} ({sum(r['passed'] for r in rows)}/{len(rows)})", "",
                  "| ID | Input | Expected behaviour | Assertion | Severity | Result | Observed |",
                  "|---|---|---|---|---|---|---|"]
        lines += [f"| {r['id']} | {cell(r['input'])} | {cell(r['expected'])} | {cell(r['assertion'])} | {r['severity']} | "
                  f"{'PASS' if r['passed'] else '**FAIL**'}{' (rerun)' if r.get('rerun') else ''} | {cell(r['observed'])[:160]} |"
                  for r in rows]
        lines += [""]
    if run_.get("history"):
        lines += ["## Earlier runs", ""] + [f"- {h['at']} (seed {h['seed']}): {h['passed']}/{h['total']}, "
                                             f"Critical {h['Critical']['passed']}/{h['Critical']['total']}"
                                             for h in run_["history"]]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--failed", action="store_true")
    ap.add_argument("--ids", nargs="*")
    ap.add_argument("--seed", type=int)
    a = ap.parse_args(argv)
    ids = set(a.ids or [])
    previous = None
    if a.failed and os.path.exists(RESULTS):
        with open(RESULTS, encoding="utf-8") as f:
            previous = json.load(f)
        ids = {r["id"] for r in previous["results"] if not r["passed"]}
        if not ids:
            print("Nothing failed last time.")
            return 0
    result = run(ids or None, a.seed)
    if previous:
        result = merge(previous, result)
    with open(RESULTS, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write(report(result))
    s = summary(result)
    print(f"{s['passed']}/{s['total']} passed · " + " · ".join(f"{k} {s[k]['passed']}/{s[k]['total']}" for k in ORDER))
    for r in result["results"]:
        if not r["passed"]:
            print(f"  FAIL {r['id']} [{r['severity']}] {r['input'][:70]} -> {r['observed'][:150]}")
    return 1 if s["Critical"]["passed"] < s["Critical"]["total"] else 0


if __name__ == "__main__":
    sys.exit(main())
