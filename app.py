#!/usr/bin/env python3
"""Sprinto Outbound Control Tower.  Run: python3 app.py   then open http://127.0.0.1:8000"""
import hashlib
import datetime
import json
import os
import re
import pathlib
import secrets
import html
import sys
import threading
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).parent


def load_env(path=ROOT / ".env"):
    if path.exists():
        # utf-8-sig: Windows Notepad may add a byte-order mark that would corrupt the first key
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


load_env()
from core import costs, discovery, drafting, google, hunter, mail, metrics, runner, scoring  # noqa: E402  (after .env)
from core.scraper import domain_of  # noqa: E402
from core.store import open_store  # noqa: E402

PAGES = {"/", "/leads", "/review", "/memory", "/metrics", "/outcomes"}
STATIC = {"/app.js": "text/javascript", "/app.css": "text/css", "/live.js": "text/javascript", "/evals.js": "text/javascript", "/open.js": "text/javascript"}
EVALS = {"running": False, "error": None}


def run_evals(store):
    """The Session 5 harness in its OWN process: some cases swap Gmail / Calendar / scraper functions for
    fakes, which must never happen inside the server that runs the real agent. Results go to the store."""
    import subprocess
    env = {k: v for k, v in os.environ.items()
           if k not in ("GMAIL_REFRESH_TOKEN", "HUBSPOT_TOKEN", "DATABASE_URL", "PGHOST", "PGPASSWORD", "GOOGLE_CLIENT_SECRET")}
    out = ROOT / "evals" / "results.json"
    before = out.stat().st_mtime_ns if out.exists() else None
    try:
        p = subprocess.run([sys.executable, str(ROOT / "evals" / "run.py")], cwd=str(ROOT), env=env,
                           capture_output=True, text=True, timeout=900)
        if not out.exists() or out.stat().st_mtime_ns == before:  # never pass an old report off as this run
            raise RuntimeError((p.stderr or p.stdout)[-300:])
        result = json.loads(out.read_text(encoding="utf-8"))
        result = dict(result, id="evals", source="run on this server", commit=os.getenv("RENDER_GIT_COMMIT", ""))
        store.put("meta", "evals", result)
        EVALS["summary"] = evals_summary(result)
        EVALS["error"] = None
    except Exception as e:
        EVALS["error"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        EVALS["running"] = False


def evals_summary(r):
    """Counts only: /healthz is public."""
    return {"passed": sum(x["passed"] for x in r["results"]), "total": len(r["results"]),
            "failed": [x["id"] for x in r["results"] if not x["passed"]], "at": r["at"],
            "commit": (r.get("commit") or "")[:7]}


def evals_after_update(store, commit, wait=45):
    """Once per deployed version, by itself (owner's request, 23 Dec 2026). A restart or a wake-up of the
    same version only reloads the saved result, so it costs nothing."""
    import time
    last = store.get("meta", "evals")
    if last and last.get("results"):
        EVALS["summary"] = evals_summary(last)
    if not commit or (last or {}).get("commit") == commit:
        return False
    time.sleep(wait)  # let the first page load come first
    with LOCK:
        if EVALS["running"]:
            return False
        EVALS["running"] = True
    run_evals(store)
    return True


def evals_state(store):
    latest = store.get("meta", "evals")
    if not latest and (ROOT / "evals" / "results.json").exists():
        latest = dict(json.loads((ROOT / "evals" / "results.json").read_text(encoding="utf-8")), source="committed run")
    return {"running": EVALS["running"], "error": EVALS["error"], "latest": latest}
LOCK = threading.Lock()  # one decision at a time: no double sends


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def state(store):
    # ICP-fit first; within that, "Right stage?" unanswered ranks lower (Evidence Map fallback); then score
    leads = sorted(store.all("leads"), key=lambda l: (not (l.get("icp") or {}).get("fit"),
                                                      not (l.get("icp") or {}).get("stage_confirmed", True), -l["score"]))
    for l in leads:
        l["excluded"] = drafting.is_excluded(store, l["domain"], l.get("company"))
        d = store.get("drafts", l["id"])
        l["draft_status"] = d["status"] if d else None
    drafts = []
    reviews = store.all("reviews")
    for d in store.all("drafts"):
        if d["status"] in ("pending", "send_unknown", "sending"):
            lead = store.get("leads", d["lead_id"])
            d["lead"] = lead
            d["violations"] = drafting.check_rules(store, lead, d["subject"], d["body"])
            # recomputed every time: a tripwire brings full review back to drafts already queued
            d["review_mode"] = metrics.review_mode(reviews, d["segment"],
                                                   (lead.get("contact") or {}).get("title", "unknown"), d["id"])
            drafts.append(d)
    drafts.sort(key=lambda d: d["created_at"])
    return {"leads": leads, "drafts": drafts, "exclusions": store.all("exclusions"),
            "corrections": sorted(store.all("corrections"), key=lambda c: c["created_at"], reverse=True),
            "metrics": metrics.report(reviews), "rules": drafting.RULES, "score_floor": drafting.SCORE_FLOOR,
            "schedule": dict(SCHEDULE), "hunter": bool(os.getenv("HUNTER_API_KEY")), "hunter_per_run": hunter.PER_RUN,
            "mail_mode": mail.mode(), "test_inbox": os.getenv("TEST_INBOX"),
            "ai": bool(os.getenv("ANTHROPIC_API_KEY")), "fatigue_at": metrics.FATIGUE_AT,
            "has_demo": any(l["source"] == "demo_fixture" for l in leads),
            "discovered": sorted(store.all("discovered"), key=lambda r: r.get("published") or r["found_at"],
                                 reverse=True)[:200],
            "feeds": discovery.feeds(), "run": dict(RUN), "shortlist_size": discovery.SHORTLIST,
            "icp_target": ICP_TARGET, "max_research": MAX_RESEARCH}


def outcome(lead):
    """Every researched company ends in one of two states: scored (Rubric 2 band) or rejected (why)."""
    if lead["band"] == "scrape_failed":
        return {"status": "failed", "note": lead["flags"][0]}
    gate = next((f for f in lead["flags"] if f.startswith(("Already certified", "Not B2B SaaS"))
                 or "outside Series A" in f), None)
    if gate:
        quote = f" “{lead['certified']['quote'][:120]}”" if lead.get("certified") else ""
        return {"status": "rejected", "note": f"Rubric 1 at research: {gate}{quote}"}
    icp = lead.get("icp") or {}
    fit = "ICP-fit" if icp.get("fit") else "not ICP-fit yet: " + "; ".join(
        f["question"] + " " + f["answer"] for f in lead.get("evidence_map", []) if f["answer"] != "yes"
        and f["question"] != "Already certified?" or f["answer"] == "possibly")
    return {"status": "scored", "score": lead["score"], "band": lead["band"], "icp_fit": bool(icp.get("fit")),
            "note": f"Rubric 2: {lead['score']}/100, {lead['band']}" + (f"; {fit}" if lead["band"] != "drop" else "")}


RUN = {"running": False}  # the one pipeline run in progress (in memory; one user, localhost)


ICP_TARGET = int(os.getenv("ICP_TARGET", "5"))  # owner: at least 5 ICP-fit companies per run
ARCHIVE_PAGES = int(os.getenv("ARCHIVE_PAGES", "6"))  # older feed pages one run may go back through
MAX_RESEARCH = int(os.getenv("MAX_RESEARCH", "40"))  # the run's ceiling: companies researched, then stop


def older_stories(store, log):
    """Yield once per older feed read. The page reached is remembered, so the next run continues from there;
    already-seen companies are skipped by discover(), so an overlap costs nothing."""
    for _ in range(ARCHIVE_PAGES):
        page = (store.get("meta", "archive") or {}).get("page", discovery.ARCHIVE_FROM)
        urls = discovery.archive_feeds(page)
        if not urls:
            return
        for url in urls:
            RUN["step"] = f"New stories used up: reading older funding news ({domain_of(url)}, page {page})"
            found = discovery.discover(store, [url], log=log)
            RUN.update(found=RUN["found"] + len(found), older=RUN["older"] + len(found),
                       passed=RUN["passed"] + sum(d.get("status") in ("shortlisted", "needs_website") for d in found))
            yield url
        store.put("meta", "archive", {"id": "archive", "page": page + 1})


def run_pipeline(store, n=discovery.SHORTLIST, log=print, target=None, cap=None):
    """Daily workflow: feeds -> Rubric 1 -> shortlist batches of n -> research -> Evidence Map, Rubric 2 + 3.
    Batches continue until `target` ICP-fit companies are found or `cap` companies were researched
    (a loop needs a limit: Session 2). Never sends."""
    target, cap = target or ICP_TARGET, cap or MAX_RESEARCH
    started = now()
    RUN.update(running=True, step="Reading funding feeds and applying Rubric 1", done=0, total=0,
               started=started, finished=None, error=None, icp_fit=0, target=target, cap=cap,
               shortlisted=0, batch=0, batch_size=n, passed=None, found=None, current=[], older=0,
               run_id="discovery-" + started)
    costs.set_run(RUN["run_id"], "Discovery run " + datetime.datetime.fromisoformat(started)
                  .astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).strftime("%d %b, %I:%M %p IST"))
    try:
        found = discovery.discover(store, log=log)
        budget = {"left": hunter.PER_RUN}  # Hunter.io lookups shared by this run
        RUN.update(found=len(found), hunter_left=budget["left"],
                   passed=sum(1 for d in found if d.get("status") in ("shortlisted", "needs_website")))
        done = fit = 0
        older = older_stories(store, log)
        while fit < target and done < cap:
            room = min(n, cap - done)
            picks = discovery.shortlist(store, room)
            while len(picks) < room:  # today's news is used up: go back through older funding stories
                RUN.update(shortlisted=done + len(picks),
                           current=[{"company": p["company"], "state": "waiting"} for p in picks])
                if next(older, None) is None:
                    break
                picks = discovery.shortlist(store, room)
            if not picks:
                break
            RUN["total"] = done + len(picks)
            RUN.update(batch=RUN["batch"] + 1, shortlisted=done + len(picks),
                       current=[{"company": p["company"], "state": "waiting"} for p in picks])
            for row in picks:
                if fit >= target:
                    break
                done += 1
                RUN["step"] = f"Researching {row['company']} ({done} researched, {fit} of {target} ICP-fit so far)"
                try:
                    lead, _ = research(store, row["domain"], discovered=row["id"], hunter_budget=budget)
                    fit += bool((lead.get("icp") or {}).get("fit"))
                    RUN["hunter_left"] = budget["left"]
                except Problem as e:
                    log(f"{row['company']}: {e}")
                except Exception as e:  # one bad site must not stop the run
                    store.put("discovered", row["id"], dict(row, status="failed", note=f"Research failed ({type(e).__name__})."))
                RUN.update(done=done, icp_fit=fit)
                cur = next((c for c in RUN["current"] if c["company"] == row["company"]), None)
                if cur:
                    got = store.get("discovered", row["id"]) or {}
                    cur["state"] = "ICP-fit" if got.get("icp_fit") else (got.get("band") or got.get("status") or "done")
            RUN["total"] = done
        RUN["step"] = "Finished" if fit >= target else \
            f"Finished with {fit} of {target} ICP-fit: " + ("no more candidates with a verified website" if done < cap
                                                         else f"stopped at the {cap}-company limit")
    except Exception as e:
        RUN.update(step="Stopped", error=f"{type(e).__name__}: {e}")
    finally:
        RUN.update(running=False, finished=now())
        costs.clear_run()


SCHEDULE = {"at": None, "next": None, "last": None}  # the in-app weekday trigger (components map: 8 AM)


def next_run(after, at="08:00"):
    """Next weekday (Mon-Fri) at `at`, local time, strictly after `after`."""
    h, m = (int(x) for x in at.split(":"))
    t = after.replace(hour=h, minute=m, second=0, microsecond=0)
    if t <= after:
        t += datetime.timedelta(days=1)
    while t.weekday() >= 5:
        t += datetime.timedelta(days=1)
    return t


def scheduler(store, at, sleep=None):
    """Runs the pipeline every weekday at `at` while the app is open. Drafts only; never sends."""
    import time
    sleep = sleep or time.sleep
    SCHEDULE["at"] = at
    while True:
        due = next_run(datetime.datetime.now(), at)
        SCHEDULE["next"] = due.isoformat(timespec="minutes")
        while datetime.datetime.now() < due:
            sleep(min(60, max(1, (due - datetime.datetime.now()).total_seconds())))
        with LOCK:
            if RUN["running"]:
                continue
            RUN["running"] = True
        SCHEDULE["last"] = datetime.datetime.now().isoformat(timespec="minutes")
        run_pipeline(store, log=lambda *a: None)


def research(store, domain, segment="", headcount=None, discovered=None, hunter_budget=None):
    """Research one company (typed in, or a funding-news candidate) and draft if it qualifies."""
    event = store.get("discovered", discovered) if discovered else None
    name = event["company"] if event else None
    if drafting.is_excluded(store, domain, name):
        if event:
            store.put("discovered", event["id"], dict(event, status="rejected",
                                                      note="Rubric 1: Existing Sprinto customer: never researched."))
        raise Problem("Existing customer or excluded domain: not researched or pitched.", 422)
    lead = scoring.research(domain, headcount=headcount, name=name, known={"growth"} if event else (),
                            news_stage=event.get("stage") if event else None)
    if event:
        discovery.apply_news(lead, event)
    lead["telemetry"]["hunter"] = hunter.enrich(lead, scoring.LADDER, budget=hunter_budget)  # after the band is final
    if event:
        store.put("discovered", event["id"], dict(event, domain=lead["domain"], **outcome(lead)))
    lead["source"] = "funding_news" if event else "live_scrape"
    lead["segment"] = segment.strip() or "B2B SaaS"
    store.put("leads", lead["id"], lead)
    with LOCK:
        _, note = drafting.make_draft(store, lead)
    return lead, note


def daily_record(store):
    """Components map output: ICP-fit companies (qualify / review) with PoC email, evidence and status."""
    import csv
    import io
    events = {r.get("domain"): r for r in store.all("discovered") if r.get("domain")}

    def cell(v):  # scraped text is untrusted: never let a spreadsheet run it as a formula
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["company", "domain", "funding", "score", "band", "contact", "title", "email", "email_source",
                "evidence", "draft_status", "flags", "researched_at"])
    for l in sorted(store.all("leads"), key=lambda l: -l["score"]):
        if l["band"] not in ("qualify", "review") or l["source"] == "demo_fixture" \
                or not (l.get("icp") or {"fit": True}).get("fit"):  # components map: ICP-fit companies only
            continue
        c, e, d = l.get("contact") or {}, events.get(l["domain"]) or {}, store.get("drafts", l["id"]) or {}
        evidence = " | ".join(f"{r['key']}: {r['evidence']['quote'][:160]}" for r in l.get("breakdown", [])
                              if r.get("evidence") and r.get("points"))
        w.writerow([cell(x) for x in (l["company"], l["domain"], e.get("headline") or e.get("round"), l["score"],
                                      l["band"], c.get("name"), c.get("title"), c.get("email"),
                                      c.get("email_source") or ("site" if c.get("email") else ""), evidence,
                                      d.get("status"), " / ".join(l.get("flags", [])), l.get("scraped_at"))])
    return out.getvalue().encode("utf-8-sig")  # BOM: Excel on Windows reads it as UTF-8


def decide(store, b):
    draft = store.get("drafts", b.get("id", ""))
    if not draft:
        raise Problem("Draft not found.", 404)
    if draft["status"] != "pending":
        raise Problem(f"Draft is “{draft['status']}”, not pending. Check the outbox before doing anything else.", 409)
    lead = store.get("leads", draft["lead_id"])
    action = b.get("action")
    why = str(b.get("why", "")).strip()
    subject = str(b.get("subject", draft["subject"])).strip()
    body = str(b.get("body", draft["body"])).replace("\r\n", "\n").strip()
    changed = subject != draft["subject"] or body != draft["body"].strip()
    if action == "approve" and changed:
        raise Problem("The text was edited. Use Inline Edit so the correction is captured.")
    if action == "edit" and not changed:
        raise Problem("Nothing changed. Use Approve instead.")
    if action in ("edit", "reject") and not why:
        raise Problem("A short “why” is required.")
    if action not in ("approve", "edit", "reject"):
        raise Problem("Unknown action.")
    tags = [t for t in b.get("tags", []) if t in ("hook", "body", "cta", "company context")]
    if action == "edit" and not tags:
        raise Problem("Pick at least one scope tag.")
    delivery = None
    if action != "reject":
        if b.get("confirm") is not True:
            raise Problem("Explicit human confirmation is required to send.")
        violations = drafting.check_rules(store, lead, subject, body)
        if violations:
            raise Problem("Blocked: " + " ".join(violations), 422)
        store.put("drafts", draft["id"], dict(draft, status="sending"))
        try:
            delivery = mail.send((lead.get("contact") or {}).get("email"), subject, body,
                                 os.getenv("TOWER_OUTBOX", str(ROOT / "outbox")))
        except Exception as e:
            # it may or may not have left: never retry automatically
            store.put("drafts", draft["id"], dict(draft, status="send_unknown"))
            raise Problem(f"Send failed or unknown ({type(e).__name__}). Check the test inbox; not retried.", 502)
    decision = {"approve": "approved", "edit": "edited", "reject": "rejected"}[action]
    before = f"{draft['subject']}\n{draft['body']}"
    after = f"{subject}\n{body}"
    share = {"approved": 0, "rejected": 100}.get(decision, metrics.change_share(before, after))
    rid = uuid.uuid4().hex[:12]
    role = (lead.get("contact") or {}).get("title", "unknown")
    # high severity: ticked by the reviewer, or found automatically in what the system wrote
    others = [l["company"] for l in store.all("leads") if l["id"] != lead["id"]]
    auto = drafting.severity(lead, draft["subject"], draft["body"], others)
    severe = bool(b.get("severe")) or bool(auto)
    store.put("reviews", rid, {"id": rid, "lead_id": lead["id"], "company": lead["company"], "decision": decision,
              "score": share, "segment": draft["segment"], "role": role, "severe": severe, "severe_auto": auto, "at": now(),
              "why": why, "delivery": delivery, "demo": lead["source"] == "demo_fixture"})
    if decision != "approved":  # one record: draft, sent text and situation never split
        store.put("corrections", rid, {"id": rid, "demo": lead["source"] == "demo_fixture", "draft": before, "created_at": now(), "why": why,
                  "final": after if decision == "edited" else None, "severe": severe, "severe_auto": auto,
                  "situation": {"company": lead["company"], "segment": draft["segment"], "stage": lead.get("stage"),
                                "trigger": draft["trigger"], "role": role, "tags": tags}})
    store.put("drafts", draft["id"], dict(draft, status=decision, subject=subject, body=body))
    if delivery:  # the first email left (or was dry-run): the conversation becomes an agent thread
        runner.start_thread(store, lead, dict(draft, subject=subject, body=body), delivery)
    return {"ok": True, "decision": decision, "delivery": delivery}


def post(store, path, b):
    if path == "/api/decide":
        with LOCK:
            return decide(store, b)
    if path == "/api/scrape":
        domain = domain_of(str(b.get("domain", "")))
        if "." not in domain:
            raise Problem("Enter a company domain, such as company.com.")
        head = str(b.get("headcount") or "")
        costs.set_run("manual-" + domain, "Research by hand: " + domain)
        try:
            lead, note = research(store, domain, str(b.get("segment") or ""), int(head) if head.isdigit() else None,
                                  str(b.get("discovered") or "") or None)
        finally:
            costs.clear_run()
        return {"ok": True, "lead": lead, "note": note}
    if path == "/api/discover":
        with LOCK:
            if RUN["running"]:
                raise Problem("A discovery run is already in progress.", 409)
            RUN["running"] = True
        threading.Thread(target=run_pipeline, args=(store,), kwargs={"log": lambda *a: None}, daemon=True).start()
        return {"ok": True, "started": True}
    if path == "/api/contact":
        lead = store.get("leads", b.get("id", ""))
        name, title, email, source = (str(b.get(k, "")).strip() for k in ("name", "title", "email", "source"))
        # lab mode never emails the prospect, so a publicly named person may be added without an address,
        # but then the public page that names them is required (no invented contacts)
        if not lead or not name or not title or (email and "@" not in email):
            raise Problem("Name and title are required; the email must be valid if given.")
        if not email and not re.match(r"https?://", source):
            raise Problem("No email: give the public page that names this person.")
        rank = next((r for r, p in scoring.LADDER if re.search(rf"\b(?:{p})\b", title, re.I)), None)
        if not rank:
            raise Problem("That title is not on the decision-maker ladder.")
        if lead.get("early_rule") and rank < 3:
            raise Problem("Under 50 people: route to the CTO or Founder.")
        if email and drafting.is_excluded(store, email):
            raise Problem("That address is on an excluded domain.", 422)
        lead["contact"] = {"name": name, "title": title, "rank": rank, "email": email or None,
                          "url": source or "added by reviewer"}
        lead["flags"] = [f for f in lead["flags"] if not f.startswith(("No decision", "Contact email"))]
        store.put("leads", lead["id"], lead)
        with LOCK:
            _, note = drafting.make_draft(store, lead)
        return {"ok": True, "note": note}
    if path == "/api/exclude":
        domain = domain_of(str(b.get("domain", "")))
        if "." not in domain:
            raise Problem("Enter a domain.")
        store.put("exclusions", domain, {"domain": domain, "reason": str(b.get("reason") or "Existing customer")})
        return {"ok": True}
    if path == "/api/retrieve":
        return drafting.retrieve(store, str(b.get("query", "")), segment=b.get("segment") or None,
                                 stage=b.get("stage") or None, floor=float(b.get("floor", drafting.SCORE_FLOOR)))
    if path == "/api/queue-cost":
        return metrics.queue_cost(max(0, int(b.get("held", 0))))
    if path == "/api/alert":
        return {"message": mail.alert(sum(d["status"] == "pending" for d in store.all("drafts")))}
    if path == "/api/simulate-reply":
        text = str(b.get("text", "")).strip()
        if not text:
            raise Problem("Type the prospect's reply.")
        r = runner.simulate_reply(store, str(b.get("thread", "")), text[:4000])
        if r is None:
            raise Problem("Thread not found.", 404)
        return {"ok": True, "reading": r}
    if path == "/api/poll":
        return {"ok": True, "handled": runner.poll(store)}
    if path == "/api/evals/run":
        if EVALS["running"]:
            raise Problem("Evals are already running.", 409)
        EVALS["running"] = True
        threading.Thread(target=run_evals, args=(store,), daemon=True).start()
        return {"ok": True, "started": True}
    if path == "/api/resolve":
        th = store.get("threads", str(b.get("thread", "")))
        if not th:
            raise Problem("Thread not found.", 404)
        if th.get("needs_human"):
            th.setdefault("handoffs", []).append(th.pop("needs_human"))
            th["log"].append({"at": runner.agent.now_ist().isoformat(), "action": "human", "detail": "marked handled by a human"})
            store.put("threads", th["id"], th)
        return {"ok": True}
    if path == "/api/clear-demo":
        for l in store.all("leads"):
            if l["source"] == "demo_fixture":
                store.delete("leads", l["id"])
                store.delete("drafts", l["id"])
        for c in ("reviews", "corrections"):
            for r in store.all(c):
                if r.get("demo"):
                    store.delete(c, r["id"])
        store.delete("exclusions", "acmecloud.example")
        store.put("meta", "seeded", {"done": True})
        return {"ok": True}
    raise Problem("Not found.", 404)


LOOPBACK = ("127.0.0.1", "localhost", "::1")


def allowed_hosts():
    """Host headers we answer (blocks DNS rebinding). Render sets RENDER_EXTERNAL_HOSTNAME."""
    extra = [os.getenv("RENDER_EXTERNAL_HOSTNAME", "")] + os.getenv("ALLOWED_HOSTS", "").split(",")
    return set(LOOPBACK) | {h.strip().lower() for h in extra if h.strip()}


def auth_on():
    """Google sign-in guards the dashboard once the OAuth client and ALLOWED_EMAILS are set (owner's flow,
    22 Dec 2026). AUTH=off is the escape hatch."""
    return google.configured() and bool(os.getenv("ALLOWED_EMAILS")) and os.getenv("AUTH", "on").lower() != "off"


def allowed_email(email):
    return email.lower() in {e.strip().lower() for e in os.getenv("ALLOWED_EMAILS", "").split(",") if e.strip()}


SESSION_HOURS = 12
PUBLIC = {"/healthz", "/login", "/auth/start", "/auth/callback", "/app.css", "/open", "/open.js", "/api/open"}
LINK_DAYS = 7


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def live_link(store):
    """The one private no-password link (owner's request, 23 Dec 2026), or None if off or expired.
    Only the key's hash is stored; making a new link or turning it off ends every session opened with it."""
    s = store.get("meta", "share")
    return s if s and s.get("hash") and s["exp"] > datetime.datetime.now(datetime.timezone.utc).timestamp() else None
LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign in · Control Tower</title>
<meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="/app.css"></head>
<body><main style="max-width:420px;margin:12vh auto;text-align:center">
<h1>Outbound Control Tower</h1><p>Sprinto · AIAS. Sign in with the Google account the owner allowed.</p>
<p>{msg}</p><p><a class="btn primary" href="/auth/start">Sign in with Google</a></p>
<p class="muted">Signing in also lets the agent send from your Gmail (to the test inbox only), read replies
in its own threads, and book on your calendar.</p></main></body></html>"""


def make_server(store, port=8000, host="127.0.0.1"):
    """Google sign-in when configured (auth_on); otherwise open, as the owner chose on 22 Dec 2026."""
    hosts = allowed_hosts()

    costs.STORE = store

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def gate(self, path=""):
            """True if the request may go on; otherwise the refusal is already sent."""
            if not self.local():
                self.reply(403, {"error": "unknown host"})
                return False
            if auth_on() and path not in PUBLIC and not self.user():
                if self.command == "GET" and not path.startswith("/api/"):
                    self.redirect("/login")
                else:
                    self.reply(401, {"error": "Sign in first."})
                return False
            return True

        def cookies(self):
            out = {}
            for part in (self.headers.get("Cookie") or "").split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    out[k] = v
            return out

        def user(self):
            sid = self.cookies().get("ct_session")
            s = store.get("sessions", sid) if sid and re.fullmatch(r"[\w-]{20,}", sid) else None
            if not s or s["exp"] <= datetime.datetime.now(datetime.timezone.utc).timestamp():
                return None
            if s.get("link"):
                share = live_link(store)
                return "private link" if share and secrets.compare_digest(share["hash"], s["link"]) else None
            return s["email"] if allowed_email(s["email"]) else None

        def owner(self):
            """Signed in with Google. A private-link visitor may use the app but not make or switch off links."""
            return self.user() not in (None, "private link")

        def share(self, path, body):
            ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
            if path == "/api/open":
                share, given = live_link(store), key_hash(str(body.get("key") or ""))
                if not share or not secrets.compare_digest(share["hash"], given):
                    raise Problem("This link has expired or was switched off. Ask the owner for a new one.", 403)
                sid = secrets.token_urlsafe(32)
                store.put("sessions", sid, {"id": sid, "email": "", "link": given, "exp": share["exp"]})
                return self.reply(200, {"ok": True}, cookies=[self.cookie("ct_session", sid, int(share["exp"] - ts))])
            if not self.owner():
                raise Problem("Only the owner, signed in with Google, can manage the link.", 403)
            if body.get("off"):
                store.delete("meta", "share")
                return self.reply(200, {"ok": True})
            key, exp = secrets.token_urlsafe(32), ts + LINK_DAYS * 86400
            store.put("meta", "share", {"id": "share", "hash": key_hash(key), "exp": exp})
            base = f"{'https' if self.secure() else 'http'}://{self.headers.get('Host')}"
            return self.reply(200, {"ok": True, "url": f"{base}/open#{key}", "days": LINK_DAYS})

        def secure(self):
            return (self.headers.get("X-Forwarded-Proto") == "https"
                    or (self.headers.get("Host") or "").split(":")[0] not in LOOPBACK)

        def cookie(self, name, value, max_age):
            flags = "; Secure" if self.secure() else ""
            return f"{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{flags}"

        def redirect(self, to, cookies=()):
            self.send_response(302)
            self.send_header("Location", to)
            for c in cookies:
                self.send_header("Set-Cookie", c)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def redirect_uri(self):
            fixed = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
            host = (self.headers.get("Host") or "").lower()
            if fixed and urllib.parse.urlsplit(fixed).netloc.lower() == host:
                return fixed
            return f"{'https' if self.secure() else 'http'}://{host}/auth/callback"

        def auth(self, path):
            if path == "/login":
                msg = html.escape(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("m", [""])[0])
                return self.reply(200, LOGIN_PAGE.format(msg=msg).encode(), "text/html")
            if path == "/logout":
                sid = self.cookies().get("ct_session")
                if sid:
                    store.delete("sessions", sid)
                return self.redirect("/login", [self.cookie("ct_session", "", 0)])
            if not google.configured():
                return self.reply(503, {"error": "Google sign-in is not configured."})
            if path == "/auth/start":
                st = secrets.token_urlsafe(24)
                return self.redirect(google.auth_url(st, self.redirect_uri()), [self.cookie("ct_state", st, 600)])
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            st, code = q.get("state", [""])[0], q.get("code", [""])[0]
            if not st or not secrets.compare_digest(st, self.cookies().get("ct_state", "")) or not code:
                return self.redirect("/login?m=" + urllib.parse.quote("Sign-in expired or was cancelled. Try again."))
            try:
                tok, email = google.exchange(code, self.redirect_uri())
            except google.GoogleError as e:
                return self.redirect("/login?m=" + urllib.parse.quote(f"Google refused: {e}"))
            if not allowed_email(email):
                return self.redirect("/login?m=" + urllib.parse.quote(f"{email} is not allowed here."),
                                     [self.cookie("ct_state", "", 0)])
            sender = os.getenv("GMAIL_SENDER", "").strip().lower()
            if not sender or sender == email:
                google.save_grant(tok, email)
            sid = secrets.token_urlsafe(32)
            exp = datetime.datetime.now(datetime.timezone.utc).timestamp() + SESSION_HOURS * 3600
            store.put("sessions", sid, {"id": sid, "email": email, "exp": exp})
            return self.redirect("/live", [self.cookie("ct_session", sid, SESSION_HOURS * 3600),
                                           self.cookie("ct_state", "", 0)])

        def reply(self, status, body, ctype="application/json", cookies=()):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            self.send_header("Cache-Control", "no-store")
            for c in cookies:
                self.send_header("Set-Cookie", c)
            self.end_headers()
            self.wfile.write(data)

        def local(self):  # blocks DNS rebinding: only hosts we serve
            host = (self.headers.get("Host") or "").lower()
            host = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.split(":")[0]
            return host in hosts

        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/healthz":  # Render's health check: no data, no auth
                return self.reply(200, {"ok": True, "evals": EVALS.get("summary"), "evals_running": EVALS["running"]})
            if not self.gate(path):
                return
            if path in ("/login", "/logout", "/auth/start", "/auth/callback"):
                return self.auth(path)
            if path == "/live":
                return self.reply(200, (ROOT / "static/live.html").read_bytes(), "text/html")
            if path == "/open":
                return self.reply(200, (ROOT / "static/open.html").read_bytes(), "text/html")
            if path == "/evals":
                return self.reply(200, (ROOT / "static/evals.html").read_bytes(), "text/html")
            if path == "/api/evals":
                return self.reply(200, evals_state(store))
            if path == "/api/live":
                return self.reply(200, dict(runner.live(store), user=self.user(), auth=auth_on(), run=dict(RUN),
                                            owner=self.owner(), link_on=bool(live_link(store)),
                                            costs=costs.summary(store.all("costs"))))
            if path in PAGES:
                return self.reply(200, (ROOT / "static/index.html").read_bytes(), "text/html")
            if path in STATIC:
                return self.reply(200, (ROOT / "static" / path[1:]).read_bytes(), STATIC[path])
            if path == "/api/state":
                return self.reply(200, state(store))
            if path == "/api/daily-record.csv":
                return self.reply(200, daily_record(store), "text/csv")
            self.reply(404, {"error": "not found"})

        def do_POST(self):
            # JSON-only + same-origin check: other websites cannot trigger actions
            if not self.gate(urllib.parse.urlsplit(self.path).path):
                return
            origin = self.headers.get("Origin")
            if (not (self.headers.get("Content-Type") or "").startswith("application/json")
                    or (origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"))):
                return self.reply(403, {"error": "refused"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 200_000:
                    raise Problem("Too large.", 413)
                body = json.loads(self.rfile.read(length) or b"{}")
                if self.path in ("/api/open", "/api/share"):
                    return self.share(self.path, body)
                self.reply(200, post(store, self.path, body))
            except Problem as e:
                self.reply(e.status, {"error": str(e)})
            except Exception as e:
                print("error:", repr(e), file=sys.stderr)
                self.reply(500, {"error": f"Unexpected error ({type(e).__name__}). See the terminal."})

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1").strip()
    store = open_store(os.getenv("TOWER_DB", str(ROOT / "tower.db")))
    if os.getenv("SEED_DEMO", "1") == "0":
        store.put("meta", "seeded", {"done": True})  # hosted: start empty, no invented demo rows
    if not store.get("meta", "seeded"):
        import seed
        seed.seed(store)
        store.put("meta", "seeded", {"done": True})
    added = drafting.load_public_customers(store, ROOT / "data" / "public_customers.txt")
    if added:
        print(f"Exclusions: added {added} existing customers from data/public_customers.txt")
    google.STORE = store
    threading.Thread(target=runner.poller, args=(store,), daemon=True).start()
    threading.Thread(target=evals_after_update, args=(store, os.getenv("RENDER_GIT_COMMIT", "")), daemon=True).start()
    port = int(os.getenv("PORT", "8000"))
    at = os.getenv("DAILY_RUN_AT", "08:00").strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", at):
        threading.Thread(target=scheduler, args=(store, at), daemon=True).start()
        print(f"Daily discovery: weekdays at {at} (local) while this app is open. DAILY_RUN_AT=off to stop.")
    print(f"Control Tower: http://{host}:{port}   mail mode: {mail.mode()}", flush=True)
    make_server(store, port, host).serve_forever()
