"""Fictional demo data. All companies use the reserved .example domain."""
import datetime

from core import drafting, metrics, scoring

NOW = datetime.datetime.now(datetime.timezone.utc)


def lead(store, domain, company, stage, headcount, contact, quotes, segment="B2B SaaS", failed=None, certified=None):
    url = f"https://{domain}/"
    signals = {k: {"quote": q, "url": url} for k, q in quotes.items()}
    total, rows = scoring.score(signals)
    rec = {"id": domain, "domain": domain, "company": company, "source": "demo_fixture", "segment": segment,
           "stage": stage, "headcount": headcount, "score": total, "breakdown": rows,
           "band": scoring.band(total), "contact": contact, "early_rule": bool(headcount and headcount < 50),
           "certified": certified, "b2b_saas": True, "scraped_at": NOW.isoformat(),
           "telemetry": {"pages": [] if failed else [url, url + "careers"], "extra_fetches": 0 if failed else 1, "cap": 4,
                         "failures": [{"url": url, "reason": failed}] if failed else [],
                         "stopped": "" if failed else "enough: all required fields filled"}}
    store.put("leads", domain, scoring.finalise(rec, failed))
    return rec


def person(name, title, rank, domain):
    return {"name": name, "title": title, "rank": rank, "url": f"https://{domain}/about",
            "email": f"{name.split()[0].lower()}@{domain}"}


def seed(store):
    for d, why in [("acmecloud.example", "Existing customer (demo)")]:
        store.put("exclusions", d, {"domain": d, "reason": why})

    fin = lead(store, "finedge.example", "FinEdge", "Series B", 120,
               person("Priya Sharma", "Head of Compliance", 1, "finedge.example"),
               {"compliance_intent": "We're hiring a Compliance Manager to lead our SOC 2 audit prep.",
                "enterprise_pressure": "Banks complete a vendor security review before going live.",
                "growth": "FinEdge raised a Series B round this year.",
                "cert_gap": "No certification claim found on the pages read.",
                "sensitive_buyers": "Lending software for banks and fintech teams.",
                "cloud_native": "Our API-first platform runs on AWS."}, "Fintech")
    led = lead(store, "ledgerloop.example", "LedgerLoop", "Series A", 34,
               person("Arjun Mehta", "CTO", 3, "ledgerloop.example"),
               {"enterprise_pressure": "Now with SSO for enterprise teams.",
                "growth": "We're hiring across engineering.",
                "cert_gap": "No certification claim found on the pages read.",
                "sensitive_buyers": "Payments reconciliation for finance teams.",
                "cloud_native": "Cloud-native SaaS on Google Cloud."}, "Fintech")
    lead(store, "shiptrack.example", "ShipTrack", "Series C", 210, None,
         {"growth": "ShipTrack announced its Series C.", "cert_gap": "No certification claim found.",
          "cloud_native": "A SaaS platform on Azure."})
    lead(store, "medbridge.example", "MedBridge", None, None, None, {}, "Healthtech",
         failed="empty_shell_needs_browser")
    lead(store, "acmecloud.example", "Acme Cloud", "Series B", 90,
         person("Neha Rao", "CISO", 1, "acmecloud.example"),
         {"enterprise_pressure": "Enterprise plan with SAML.", "growth": "Series B.",
          "compliance_intent": "Hiring a GRC lead.", "cert_gap": "No certification claim found."})

    # history so the metrics and retrieval screens have something to show
    generic = "Hi {n}, Sprinto helps SaaS companies automate compliance. We'd love to show you how our platform can help."
    better = ("Hi {n}, saw {c} just started prepping for SOC 2. That's usually when evidence collection becomes a "
              "scramble. We built the piece that auto-maps your existing controls to the SOC 2 checklist. Worth a "
              "15-min look before the auditor conversation starts?")
    examples = [("Priya", "FinEdge", "Series B", 16, "edited"), ("Karan", "PayNest", "Series B", 15, "edited"),
                ("Meera", "Lendly", "Series A", 14, "rejected"), ("Dev", "CoinDesk Labs", "Series B", 13, "edited"),
                ("Isha", "Vaultly", "Series B", 9, "edited"), ("Rahul", "Credable Demo", "Series B", 8, "approved"),
                ("Sana", "PayGrid Demo", "Series A", 7, "approved"), ("Om", "Finlane", "Series B", 6, "edited"),
                ("Tara", "Ledgerly", "Series B", 0, "approved"), ("Vik", "Kredo", "Series B", 0, "approved"),
                ("Ana", "Mintway", "Series B", 0, "approved"), ("Jai", "Paylo", "Series A", 0, "edited"),
                ("Ria", "Fundly", "Series B", 0, "approved")]
    for i, (n, c, stage, days, decision) in enumerate(examples):
        draft = generic.format(n=n) if days > 5 else better.format(n=n, c=c)
        final = draft if decision == "approved" else better.format(n=n, c=c) if days > 5 else draft.replace("15-min", "quick")
        at = (NOW - datetime.timedelta(days=days)).isoformat()
        share = 0 if decision == "approved" else 100 if decision == "rejected" else metrics.change_share(draft, final)
        store.put("reviews", f"demo{i}", {"id": f"demo{i}", "lead_id": f"demo{i}", "company": c, "decision": decision,
                  "score": share, "segment": "Fintech", "role": "Head of Compliance", "severe": False, "at": at,
                  "demo": True})
        if decision == "edited" and days > 5:
            store.put("corrections", f"demo{i}", {"id": f"demo{i}", "draft": draft, "final": final, "created_at": at,
                      "why": "Generic value prop swapped for a timed hook tied to the audit trigger",
                      "demo": True, "situation": {"company": c, "segment": "Fintech", "stage": stage,
                      "trigger": "compliance_intent audit-prep hiring signal", "role": "Head of Compliance",
                      "tags": ["hook", "cta"]}})

    for rec in (fin, led):
        drafting.make_draft(store, store.get("leads", rec["id"]))
