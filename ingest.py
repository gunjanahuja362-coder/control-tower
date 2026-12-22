#!/usr/bin/env python3
"""Scheduled ingestion. Creates drafts; never sends.

  py ingest.py --feeds      read funding-news feeds, apply Rubric 1, then research and score the
                            shortlist of 10 (Rubric 2 and 3); every company ends scored or rejected
  py ingest.py [file]       domains.txt: one "domain[,segment[,headcount]]" per line

Companies researched in the last 7 days are skipped."""
import datetime
import os
import sys

import app
from core import discovery, drafting, mail
from core.scraper import domain_of
from core.store import open_store

MAX_RESEARCH = 10
store = open_store(os.getenv("TOWER_DB", str(app.ROOT / "tower.db")))
drafting.load_public_customers(store, app.ROOT / "data" / "public_customers.txt")


def recent(domain):
    old = store.get("leads", domain)
    return old and (datetime.datetime.now(datetime.timezone.utc)
                    - datetime.datetime.fromisoformat(old["scraped_at"])).days < 7


def run(domain, segment="", headcount=None, discovered=None):
    if recent(domain):
        print(domain, "skipped: researched this week")
        return
    try:
        lead, note = app.research(store, domain, segment, headcount, discovered)
        print(domain, lead["band"], lead["score"], note or "draft ready")
    except app.Problem as e:
        print(domain, "skipped:", e)
    except Exception as e:  # one bad site never stops the run
        print(domain, "error:", type(e).__name__)


if "--feeds" in sys.argv:  # the daily run (weekdays 8 AM in the components map)
    app.run_pipeline(store, MAX_RESEARCH)
    print(app.RUN)
    left = len(discovery.shortlist(store, 10 ** 6))
    if left:
        print(f"{left} shortlisted candidates left for the next run.")
else:
    path = next((a for a in sys.argv[1:] if not a.startswith("--")), str(app.ROOT / "domains.txt"))
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")] + ["", ""]
        run(domain_of(parts[0]), parts[1], int(parts[2]) if parts[2].isdigit() else None)
pending = sum(d["status"] == "pending" for d in store.all("drafts"))
if pending:
    print(mail.alert(pending))
