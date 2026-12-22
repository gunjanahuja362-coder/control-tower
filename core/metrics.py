"""Disagreement score: approved = 0, edited = share of text changed, rejected = 100."""
import collections
import datetime
import difflib
import hashlib
import re

MIN_N = 5
THRESHOLD = 30
SAMPLE_RATE = 0.2
FATIGUE_AT = 50


def change_share(before, after):
    a, b = re.findall(r"\S+", before), re.findall(r"\S+", after)
    if a == b:
        return 0.0
    return round(100 * (1 - difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()), 1)


def week_of(iso):
    y, w, _ = datetime.datetime.fromisoformat(iso).isocalendar()
    return f"{y}-W{w:02d}"


def summarise(rows, min_n=MIN_N):
    n = len(rows)
    edited = [r for r in rows if r["decision"] == "edited"]
    rejected = sum(r["decision"] == "rejected" for r in rows)
    enough = n >= min_n
    return {"n": n, "enough": enough,
            "score": round(sum(r["score"] for r in rows) / n, 1) if enough else None,
            "edit_rate": round(100 * len(edited) / n) if enough else None,
            "magnitude": round(sum(r["score"] for r in edited) / len(edited), 1) if enough and edited else None,
            "rejection_rate": round(100 * rejected / n) if enough else None,
            "severe": sum(bool(r.get("severe")) for r in rows)}


def report(reviews, min_n=MIN_N, threshold=THRESHOLD):
    weeks = sorted({week_of(r["at"]) for r in reviews})
    groups = collections.defaultdict(list)
    for r in reviews:
        groups[(r["segment"], r["role"])].append(r)
    segments = []
    for (segment, role), rows in sorted(groups.items()):
        history = [dict(summarise([r for r in rows if week_of(r["at"]) == w], min_n), week=w) for w in weeks]
        history = [h for h in history if h["n"]]
        scored = [h for h in history if h["enough"]]
        latest = history[-1]
        converged = (len(scored) >= 2 and latest["enough"] and
                     all(h["score"] <= threshold and not h["severe"] and not h["rejection_rate"]
                         for h in scored[-2:]))
        earlier_good = any(h["score"] <= threshold for h in scored[:-1])
        if latest["severe"] or (earlier_good and latest["enough"] and latest["score"] > threshold):
            state = "Dynamic Tripwire"
        elif converged:
            state = "Strategic Automation"
        else:
            state = "Targeted Review"
        segments.append({"segment": segment, "role": role, "state": state, "weeks": history,
                         "flag": bool(latest["enough"] and latest["score"] > threshold)})
    current = [r for r in reviews if weeks and week_of(r["at"]) == weeks[-1]]
    return {"week": weeks[-1] if weeks else None, "overall": summarise(current, min_n),
            "trend": [dict(summarise([r for r in reviews if week_of(r["at"]) == w], min_n), week=w) for w in weeks],
            "segments": segments, "min_n": min_n, "threshold": threshold,
            "sample_rate": SAMPLE_RATE, "severe_total": sum(bool(r.get("severe")) for r in reviews)}


def sampled(draft_id, rate=SAMPLE_RATE):
    """Stable 20% sample: the same draft always lands in or out of the sample."""
    return int(hashlib.sha256(draft_id.encode()).hexdigest()[:8], 16) % 100 < rate * 100


def review_mode(reviews, segment, role, draft_id):
    """How closely a human reads this draft. The threshold is a shape: only a converged
    (segment, role) gets a lighter read, a 20% sample still gets the full read forever, and the
    tripwire brings full review back. Every mode still needs an explicit human approval to send."""
    state = next((s["state"] for s in report(reviews)["segments"]
                  if s["segment"] == segment and s["role"] == role), "Targeted Review")
    if state != "Strategic Automation":
        return {"state": state, "mode": "full", "why": f"{state}: every draft gets a full review."}
    if sampled(draft_id):
        return {"state": state, "mode": "full", "why": "Sampled (20%): full review even in a converged segment."}
    return {"state": state, "mode": "light", "why": "Converged segment: spot-check the hook and facts, then approve."}


def queue_cost(held, reply=0.075, attend=0.85, win=0.20, acv_lakh=5):
    replies = held * reply
    meetings = replies * attend
    deals = meetings * win
    return {"held": held, "replies": round(replies, 2), "meetings": round(meetings, 2),
            "deals": round(deals, 2), "lakh": round(deals * acv_lakh, 1)}
