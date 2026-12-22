"""Hunter.io contact lookup (components map: "Find contacts via Hunter.io API using role hierarchy").

Optional: runs only when HUNTER_API_KEY is set, and only for leads that reached "qualify" or "review"
(Rubric 2: under 40 is dropped "before burning compute on contact discovery"). It is an official API,
so the deck's order (API before scraping) is respected. Never guesses an address: only what Hunter
returns, and only a person whose position is on the Rubric 3 ladder.
"""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.hunter.io/v2/domain-search"
MIN_CONFIDENCE = 70
PER_RUN = int(os.getenv("HUNTER_PER_RUN", "15"))  # owner's cap: at most 15 lookups per discovery run


def _reason(err):
    """Hunter's own error text ({"errors": [{"id", "details"}]}), never the request URL (it holds the key)."""
    try:
        with err:
            e = (json.loads(err.read() or b"{}").get("errors") or [{}])[0]
        text = f"{e.get('id', '')} {e.get('details', '')}".strip()
    except Exception:
        text = ""
    return re.sub(r"api_key=\S+", "api_key=…", text)[:160] or "no details"


def _get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "control-tower"}), timeout=20) as r:
        return json.load(r)


def candidates(data, ladder, early=False):
    """Hunter's people, ranked by the ladder; under 50 people only the CTO or founder rungs."""
    out = []
    for e in (data.get("data") or {}).get("emails") or []:
        position = e.get("position") or ""
        rank = next((r for r, p in ladder if re.search(rf"\b(?:{p})\b", position, re.I)), None)
        if not rank or (early and rank < 3) or not e.get("value"):
            continue
        if (e.get("confidence") or 0) < MIN_CONFIDENCE:
            continue
        name = " ".join(x for x in (e.get("first_name"), e.get("last_name")) if x) or e["value"].split("@")[0]
        out.append({"name": name, "title": position, "rank": rank, "email": e["value"],
                    "url": "hunter.io", "confidence": e.get("confidence")})
    return sorted(out, key=lambda c: (c["rank"], -(c["confidence"] or 0)))


def enrich(lead, ladder, get=_get, budget=None):
    """Fill the contact (or its missing email) from Hunter. Returns a short note for telemetry.
    budget: {"left": n} shared across one discovery run; each API call spends one."""
    key = os.getenv("HUNTER_API_KEY")
    if not key:
        return "Hunter.io: no HUNTER_API_KEY, skipped."
    if lead.get("band") not in ("qualify", "review"):
        return f"Hunter.io: lead is “{lead.get('band')}”, skipped (saves credits)."
    if not (lead.get("icp") or {"fit": True}).get("fit"):
        # components map: contacts are looked up only after "enough evidence"; a lead flagged for a
        # human (B2B SaaS not confirmed, possibly certified) goes to the human first
        return "Hunter.io: not ICP-fit yet (flagged for a human), skipped (saves credits)."
    contact = lead.get("contact")
    if contact and contact.get("email"):
        return "Hunter.io: contact already has a published email, skipped."
    if budget is not None:
        if budget["left"] <= 0:
            return f"Hunter.io: this run's {PER_RUN} lookups are used up; add the contact by hand."
        budget["left"] -= 1
    try:
        # 10 is the most the owner's plan returns per search (live error, 22 Dec 2026); ask for
        # senior / executive people only, so those 10 are the ones the ladder can use
        data = get(API + "?" + urllib.parse.urlencode({"domain": lead["domain"], "api_key": key, "limit": 10,
                                                         "seniority": "senior,executive"}))
        if get is _get:
            from . import costs
            costs.hunter(lead["domain"])
    except urllib.error.HTTPError as e:
        return f"Hunter.io failed (HTTP {e.code}: {_reason(e)}); contact unchanged."
    except Exception as e:
        return f"Hunter.io failed ({type(e).__name__}); contact unchanged."
    found = candidates(data, ladder, lead.get("early_rule"))
    same = next((c for c in found if contact and c["name"].lower() == contact["name"].lower()), None)
    if same and same["rank"] <= found[0]["rank"]:  # the person the site named, now with an address
        lead["contact"] = dict(contact, email=same["email"], email_source="hunter.io")
    elif found and (not contact or found[0]["rank"] <= contact["rank"]):
        # Rubric 3: the highest rung with an address. The site's person without one is kept as a note.
        lead["contact"] = dict(found[0], email_source="hunter.io")
        if contact:
            lead["contact"]["site_named"] = f"{contact['name']} ({contact['title']}): no address found"
    elif contact:
        return f"Hunter.io: no address for {contact['name']} and nobody at or above that rung."
    else:
        return "Hunter.io: nobody on the ladder."
    lead["flags"] = [f for f in lead.get("flags", []) if not f.startswith(("No decision", "Contact email"))]
    lead["flags"].append(f"Email from Hunter.io ({lead['contact']['email']}): verify before any real outreach.")
    return f"Hunter.io: {lead['contact']['name']} ({lead['contact']['title']})."
