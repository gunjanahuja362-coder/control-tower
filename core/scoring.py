"""Rubric 1 (gate), Rubric 2 (100 points), Rubric 3 (contact ladder) and the research loop.

Every point is tied to a quoted sentence and its URL. "Do we know enough?" is
decided in code from filled fields, never by asking a model.
"""
import datetime
import re
import urllib.parse

from .scraper import MAX_EXTRA, ScrapeError, Site, domain_of

WEIGHTS = {
    "enterprise_pressure": (25, "Enterprise buyer pressure"),
    "compliance_intent": (25, "Active compliance intent"),
    "growth": (15, "Growth momentum"),
    "cert_gap": (15, "Certification gap"),
    "sensitive_buyers": (10, "Security-sensitive buyers"),
    "cloud_native": (10, "Cloud-native stack"),
}
# Tuned on 5 real sites (Dec 2026). Removed after false positives: bare "SSO"/"SAML" (a product
# feature, not buyer pressure), bare "procurement" (a department), bare "SaaS" (every site says
# it), bare "insurance"/"payments" (employee benefits, product examples).
PATTERNS = {
    "enterprise_pressure": r"security questionnaires?|vendor (security |risk )?(review|assessment)s?|security reviews?|procurement (team|process|review|requirements?)|enterprise (customers|clients|buyers|plan|tier)|Fortune (50|100|500|1000)\b",
    "compliance_intent": r"(prepar\w+|pursu\w+|working towards?|getting ready|readiness|audit[- ]prep\w*|in progress)[^.\n]{0,60}(SOC ?2|ISO ?27001|audit|compliance)|(hiring|looking for|join us as)[^.\n]{0,60}(compliance|GRC|security) (manager|lead|analyst|engineer|officer)",
    "growth": r"Series [A-C]\b|raised \$?\d|funding round|we'?re hiring|we are hiring|now hiring|open (roles|positions)|current openings|join our (growing )?team|\d+x growth",
    "sensitive_buyers": r"\b(banks|banking|fintechs?|financial (services|institutions)|credit unions|lenders|insurers|insurance (companies|carriers|providers)|health ?care (providers|organi[sz]ations|companies|systems)|hospitals|government agencies|public sector|payment (providers|processors|companies))\b",
    "cloud_native": r"\b(AWS|Amazon Web Services|Google Cloud|GCP|Azure|Kubernetes|cloud[- ]native|API[- ]first)\b",
}
ROLE_OPEN = r"\b(compliance|GRC) (manager|lead|analyst|officer)\b"
# a sentence about the company's own staff, not its buyers
NOT_BUYERS = re.compile(r"\b(benefits?|perks?|you and your family|your family|employees? get|we offer|our team gets"
                        r"|integrat\w* with|partner\w* with|APIs with"  # partners are not buyers
                        r"|than (?:traditional |other |legacy )?banks)\b"  # a comparison, not buyers
                        r"|\b(?:engineer|manager|designer|developer|intern|analyst|lead),", re.I)  # a job title
# "Think of us as 'AWS for financial services'": a metaphor, not a stack
NOT_STACK = re.compile(r"\b(AWS|Azure|Google Cloud|GCP|Kubernetes) (for|of) |think of us as", re.I)
CERT_NAMES = r"(SOC ?2(?: Type ?(?:I{1,2}|[12]))?|ISO(?:/IEC)? ?27001)"
# a claim of holding it, not merely a mention
CERTIFIED = re.compile(
    rf"(?:we (?:are|'re)|is|are)\s+(?:fully )?{CERT_NAMES}[\s-]*(?:certified|compliant|attested)"
    rf"|{CERT_NAMES}[\s-]*(?:certified|compliant|attested)\b"
    # "ISO/IEC 27001:2013, SOC 2 Type 2, and GDPR certified": a list, then the claim
    rf"|{CERT_NAMES}[^.\n]{{0,60}}\b(?:certified|attested)\b"
    rf"|(?:achieved|completed|received|earned|passed)[^.\n]{{0,40}}{CERT_NAMES}", re.I)
NOT_YET = re.compile(r"prepar|pursu|working towards|getting ready|readiness|in progress|not yet|become|becoming|help[s]? (you|companies|teams)|ensure (you|your)", re.I)
# "Certified across four compliance standards" followed by a line that names them
CERT_HEADING = re.compile(r"^(?:\w+ )?(certified|certifications?|compliance certifications|attestations|independently audited)\b", re.I)
# a line that is only a badge: "SOC 2 Type II", "ISO 27001" (could be a product feature: verify)
BADGE = re.compile(rf"^{CERT_NAMES}(?: certified)?$", re.I)
TRUST_REVIEWS = re.compile(r"trustpilot|trustradius", re.I)  # review sites, not trust centres
# Evidence Map, "B2B SaaS?": sufficient when "the description names who buys it". One sentence that
# names a software product AND a business buyer (the old check accepted the two words pages apart).
PRODUCT = r"\b(SaaS|software|platform|APIs?|tool(?:s|kit)?|app|solutions?|suite|automat\w+|AI|agents?|copilot|infrastructure|dashboard|workflows?)\b"
BIZ_BUYER = (r"\b(B2B|businesses|companies|enterprises?|organi[sz]ations|teams|startups|scale-?ups|banks|lenders"
             r"|insurers|fintechs|merchants|retailers|brands|developers|engineers|employers|manufacturers"
             r"|hospitals|health systems|law firms|agencies|governments?|CFOs?|CISOs?|CTOs?|(?-i:IT)|MSPs"
             r"|(?:a|your|every) (?:company|business|organi[sz]ation)"
             r"|(?:sales|finance|HR|security|compliance|legal|ops|operations|support|revenue|GTM|data|product|growth"
             r"|platform|engineering|marketing|procurement|risk)(?: and \w+)? (?:teams?|leaders?|leadership|departments?))\b")
# "Our team of 140+ is composed of experts in ... workflow": the company's own staff, not its buyer
OWN_STAFF = re.compile(r"\b(?:our|the) (?:team|people|employees|staff|founders)\b|\bwe(?:'re| are) (?:a team|hiring)\b", re.I)
# a NO: the homepage sells to people, not businesses (Evidence Map short-circuit: disqualify and stop)
CONSUMER_BUYER = re.compile(r"\b(add to cart|shop now|buy now|free (?:shipping|delivery)|order (?:now|online)"
                            r"|cash on delivery|download (?:the|our) app|get the app|for (?:you and your family"
                            r"|patients|students|parents|kids|families|consumers|individuals|travell?ers|shoppers"
                            r"|gamers)|book (?:a|your) (?:ride|table|stay|appointment|test)|our (?:stores|outlets"
                            r"|restaurants)|policy ?holders)\b", re.I)
# Evidence Map, "Right stage?": any one of funding stage named, 5+ open roles, enterprise tier on pricing
ENTERPRISE_TIER = re.compile(r"^(?:enterprise)(?: plan| tier)?$|\benterprise (?:plan|tier|edition)\b", re.I)
JOB_LINK = re.compile(r"(?:/(?:jobs?|careers?|positions|openings|roles)/[^/?#]+|greenhouse\.io/.+/jobs/|"
                      r"lever\.co/[^/]+/[0-9a-f-]{8,}|ashbyhq\.com/[^/]+/[0-9a-f-]{8,}|workable\.com/.+/j/)", re.I)


# Tightened 22 Dec 2026 (owner: "tighten the check"): a product word and a buyer anywhere in one sentence
# let through "Six recruiting agencies want our tool ...", "Teams and agents should be able to explore ...",
# and a quantum-computer maker. Now the sentence must SAY who buys the software, on a page that describes
# the product, and must not be about hardware.
SOFTWARE = (r"(?:\b(?:SaaS|software|platform|APIs?|app|application|suite|dashboard|copilot|tool(?:s|kit)?)\b"
            r"|\b(?:AI|agentic|automation) (?:agents?|platform|assistant|copilot|software|layer)\b"
            r"|\bAI\b(?= (?:\w+ ){0,2}for\b))")  # "Sovereign AI for a company"
# an Enterprise plan sold with SSO / SCIM / audit logs is enterprise SaaS in the company's own words
ENTERPRISE_FEATURES = re.compile(r"\benterprise\b[^.;!?]{0,80}\b(?:SSO|SAML|SCIM|RBAC|audit logs?)\b"
                                 r"|\b(?:SSO|SAML|SCIM|RBAC|audit logs?)\b[^.;!?]{0,80}\benterprise\b", re.I)
B2B_PHRASES = [
    re.compile(rf"{SOFTWARE}[^.;:!?]{{0,60}}?\b(?:for|built for|designed for|made for|purpose-built for|helps?|helping"
               rf"|enables?|empowers?|lets|used by|trusted by|loved by|that gives)\b[^.;:!?]{{0,40}}?{BIZ_BUYER}", re.I),
    re.compile(rf"{BIZ_BUYER}[^.;:!?]{{0,50}}?\b(?:use|uses|run on|runs on|trust|rely on|relies on|choose|build on"
               rf"|automate [\w ]{{1,25}} with|manage [\w ]{{1,25}} with)\b[^.;:!?]{{0,50}}?{SOFTWARE}", re.I),
    re.compile(rf"{SOFTWARE}[^.;:!?]{{0,40}}?\b(?:that|which)\b[^.;:!?]{{0,25}}?{BIZ_BUYER}[^.;:!?]{{0,20}}?"
               rf"\b(?:use|uses|run|trust|rely on|love|need)\b", re.I),
    re.compile(r"\b(?:B2B (?:SaaS|software|platform)|enterprise (?:SaaS|software)|SaaS (?:platform|company|solution) for)\b", re.I),
]
# only pages that describe the product: not blog posts, stories, job ads or press
DESCRIPTION_PAGE = re.compile(r"^/?$|^/(?:products?|platform|solutions?|about|company|pricing|features|use-?cases?"
                              r"|industr\w*|why\b|enterprise|how-it-works|overview)", re.I)
HARDWARE = re.compile(r"\b(?:quantum (?:computers?|computing|processors?|hardware)|hardware|semiconductors?|chips?"
                      r"|robots?|robotics|drones?|satellites?|rockets?|sensors?|batter(?:y|ies)|electric vehicles?"
                      r"|medical devices?|wearables?|turbines?|reactors?|lab-grown)\b", re.I)
NOT_HARDWARE = re.compile(r"\b(?:no|without|any|existing) (?:new )?hardware\b|hardware-agnostic", re.I)


def _description_pages(pages):
    for url, page in pages.items():
        path = urllib.parse.urlsplit(url).path if url.startswith("http") else "/jobs"
        if DESCRIPTION_PAGE.search(path):
            yield url, page


def b2b_evidence(pages, company=None):
    """(yes, no). Yes: a sentence on a product-description page that says software (or the company, by
    name) is for, or used by, a business buyer; or an Enterprise plan with SSO / audit logs.
    No: the homepage sells to people, or its title / a "we build" sentence describes hardware."""
    phrases = list(B2B_PHRASES)
    if company and len(company) >= 3:  # "lemlist is built for sales and growth teams"
        name = re.escape(company)
        phrases += [re.compile(rf"\b{name}\b[^.;:!?]{{0,30}}?\b(?:is built for|is designed for|is made for|is the \w+(?: \w+)? for"
                               rf"|helps|gives|lets|enables|empowers)\b[^.;:!?]{{0,40}}?{BIZ_BUYER}", re.I),
                    re.compile(rf"{BIZ_BUYER}[^.;:!?]{{0,50}}?\b(?:use|uses|run|runs|trust|rely on|choose)\b"
                               rf"[^.;:!?]{{0,50}}?\b(?:with|on)? ?{name}\b", re.I)]
    phrases.append(ENTERPRISE_FEATURES)
    for url, page in _description_pages(pages):
        for s in sentences(page["text"]):
            if len(s) > 300 or NOT_BUYERS.search(s) or OWN_STAFF.search(s) or re.match(r"^[\"“‘']", s) \
                    or (HARDWARE.search(s) and not NOT_HARDWARE.search(s)):
                continue
            m = next(filter(None, (p.search(s) for p in phrases)), None)
            if m:
                return {"quote": excerpt(s, m), "url": url}, None
    for url, page in pages.items():
        for s in sentences(page["text"]):
            m = CONSUMER_BUYER.search(s)
            if m:
                return None, {"quote": excerpt(s, m), "url": url}
    for url, page in list(pages.items())[:1]:  # the homepage title, or "we build ... hardware"
        title = page["text"].split("\n", 1)[0]
        for s in [title] + [x for x in sentences(page["text"]) if re.search(
                r"\bwe (?:build|make|design|manufacture|develop)\b", x, re.I)]:
            m = HARDWARE.search(s)
            if m and not NOT_HARDWARE.search(s) and not re.search(rf"{SOFTWARE}[^.]{{0,40}}for", s, re.I):
                return None, {"quote": excerpt(s, m), "url": url, "why": "hardware"}
    return None, None


def stage_evidence(pages, stage, roles):
    """The first fact that answers "Right stage?", with its source; None if none does."""
    if stage:
        return {"answer": f"funding stage named: {stage['value']}", "url": stage.get("url", "")}
    if roles >= 5:
        return {"answer": f"{roles} open roles", "url": ""}
    for url, page in pages.items():
        links = {l for l in page.get("links", []) if JOB_LINK.search(l)}
        if re.search(r"career|/jobs?\b", url, re.I) and len(links) >= 5:
            return {"answer": f"{len(links)} open roles listed", "url": url}
        if re.search(r"pricing|plans", url, re.I):
            for line in page["text"].split("\n"):
                if len(line.split()) <= 6 and ENTERPRISE_TIER.search(line.strip()):
                    return {"answer": f"enterprise tier on pricing: “{line.strip()}”", "url": url}
    return None
def sentences(text):
    for line in text.split("\n"):
        for s in re.split(r"(?<=[.!?])\s+", line):
            if s.strip():
                yield s.strip()


def excerpt(s, m, width=300):
    """The quote must show the words that earned the points, even in a long keyword-stuffed line."""
    if len(s) <= width:
        return s
    start = max(0, min(m.start() - width // 2, len(s) - width))
    return ("…" if start else "") + s[start:start + width].strip() + ("…" if start + width < len(s) else "")


def find(pattern, pages, skip=None):
    for url, page in pages.items():
        for s in sentences(page["text"]):
            m = re.search(pattern, s, re.I)
            if m and not (skip and skip.search(s)):
                return {"quote": excerpt(s, m), "url": url}
    return None


def certification(pages, company=None):
    """A claim that the company holds SOC 2 / ISO 27001. Returns (claim, badge): badge is a bare
    "SOC 2 Type II" line, which may be the company's or a framework its product supports."""
    own = rf"(?:\bwe\b|\bour (?:platform|company|product|organi[sz]ation)\b{'|' + re.escape(company) if company else ''})"
    complies = re.compile(rf"{own}\s+(?:compl(?:y|ies) with|(?:is|are) (?:fully )?compliant with|(?:is|are|have been|has been) (?:independently )?audited (?:against|for))[^.\n]{{0,80}}{CERT_NAMES}", re.I)
    badge = None
    for url, page in pages.items():
        lines = page["text"].split("\n")
        for i, line in enumerate(lines):
            for s in sentences(line):
                if (CERTIFIED.search(s) or complies.search(s)) and not NOT_YET.search(s):
                    return {"quote": s[:300], "url": url}, None
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if len(line.split()) <= 8 and CERT_HEADING.search(line) and re.search(CERT_NAMES, nxt, re.I) \
                    and not NOT_YET.search(line + " " + nxt):
                return {"quote": f"{line} {nxt}"[:300], "url": url}, None
            if not badge and BADGE.match(line.strip()):
                badge = {"quote": line.strip(), "url": url}
        if CERTIFIED.search(page.get("footer", "")) and not NOT_YET.search(page.get("footer", "")):
            return {"quote": page["footer"][:300], "url": url}, None
        for link in page.get("links", []):
            host = urllib.parse.urlsplit(urllib.parse.urljoin(url, link)).hostname or ""
            if not badge and re.search(r"(^|\.)trust(center)?\.|\.trust\.site$|safebase\.io$", host) \
                    and not TRUST_REVIEWS.search(host):
                badge = {"quote": f"Trust centre linked: {host}", "url": url}
    return None, badge


def extract(pages, company=None):
    skips = {"sensitive_buyers": NOT_BUYERS, "cloud_native": NOT_STACK}
    signals = {k: find(p, pages, skips.get(k)) for k, p in PATTERNS.items()}
    # a bare "Compliance Manager" is an open role only on a careers or job page; on a team page
    # ("Emily Verlinde, Chief Compliance Officer") it is someone already employed, not intent
    jobs_pages = {u: p for u, p in pages.items() if re.search(r"career|/jobs?\b|greenhouse|lever\.co", u, re.I)}
    signals["compliance_intent"] = signals["compliance_intent"] or find(ROLE_OPEN, jobs_pages)
    cert, badge = certification(pages, company)
    # no gap points while a badge is unexplained: absence of a claim is not proof of a gap
    signals["cert_gap"] = None if cert or badge or not pages else {
        "quote": "No certification claim found on the pages read (absence, not proof: verify).",
        "url": next(iter(pages))}
    stage = None
    for url, page in pages.items():
        m = re.search(r"Series ([A-K])\b", page["text"])
        if m:
            stage = {"value": "Series " + m.group(1), "url": url}
            break
    b2b, not_b2b = b2b_evidence(pages, company)
    return {"signals": signals, "certified": cert, "cert_badge": badge, "stage": stage,
            "b2b_saas": b2b, "not_b2b": not_b2b}


def score(signals):
    rows = [{"key": k, "label": label, "max": pts, "points": pts if signals.get(k) else 0,
             "evidence": signals.get(k)} for k, (pts, label) in WEIGHTS.items()]
    return sum(r["points"] for r in rows), rows


def band(total):
    return "qualify" if total >= 70 else "review" if total >= 40 else "drop"


# ---------- Rubric 3 ----------
LADDER = [
    (1, r"Head of (Information )?Security|CISO|Chief Information Security Officer|Head of Compliance"
        r"|Chief Compliance Officer|(Chief )?Security Officer"),
    (2, r"Head of IT|Director of Infrastructure"),
    (3, r"CTO|CPTO|Chief Technology Officer|Chief Product (?:and|&) Technology Officer|VP,? (of )?Engineering"),
    (4, r"(Co[- ]?)?Founder|CEO|Chief Executive Officer"),
]
NAME = r"([A-Z][a-z'\-]+(?: [A-Z][a-z'\-]+){1,2})"
# capitalised words that look like a name on a team page but are headings or buttons
NOT_NAMES = {"our", "the", "meet", "team", "leadership", "founders", "founding", "about", "book", "get",
             "read", "learn", "contact", "join", "view", "board", "advisors", "advisory", "investors",
             "management", "executive", "people", "us", "story", "more", "demo", "see", "watch"}
# "Name, CTO, OtherCo" / "CTO at OtherCo": a customer quote, not this company's staff
ELSEWHERE = re.compile(r"^\s*(?:,|\bat\b|@|\bof\b|\||[-–—])\s*(.+)", re.I)


def _is_name(text):
    return bool(re.fullmatch(NAME, text)) and not {w.lower() for w in text.split()} & NOT_NAMES


def _other_company(rest, company):
    m = ELSEWHERE.match(rest)
    return bool(m and m.group(1).strip() and not (company and company.lower() in m.group(1).lower()))


QUOTED = re.compile(r"^[\"“'‘]|[\"”'’]$")  # a testimonial line: "…loved it."
# "& CTO", "and Co-Founder", never "of Acme" / "at Acme" (that is the company, checked separately)
AND_TITLE = r"(?i: (?:&|and) (?!of\b|at\b)[\w-]+(?: (?!of\b|at\b)[\w-]+)?)?"


def find_contacts(pages, company=None):
    found = {}
    for url, page in pages.items():
        lines = page["text"].split("\n")
        for i, line in enumerate(lines):
            prev = lines[i - 1].strip() if i else ""
            for rank, title in LADDER:
                # "Name, Title" on one line; "NameTitle" glued by the page's markup; or name and
                # title on consecutive lines
                m = re.search(rf"(?P<name>{NAME[1:-1]})\s*(?:,|\s[-–—|]|\()\s*"
                              rf"(?P<title>(?i:{title})\b{AND_TITLE})", line) \
                    or re.match(rf"(?P<name>[A-Z][a-z'\-]+(?: [A-Z][a-z'\-]+){{1,2}}?)"
                                rf"(?P<title>(?:{title}){AND_TITLE})\b", line)
                if m and (not _is_name(m["name"]) or _other_company(line[m.end():], company)
                          or (m.start() == 0 and QUOTED.search(prev))):
                    m = None
                if not m and i and re.fullmatch(rf"(?i:(?:{title})(?: (?:&|and) [\w &-]+)?)", line.strip()):
                    nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
                    before = lines[i - 2].strip() if i > 1 else ""
                    if _is_name(prev) and not re.match(r"(?i)(at|@)\s", nxt) \
                            and not QUOTED.search(before) and not QUOTED.search(nxt):
                        m = {"name": prev, "title": line.strip()}
                if m:
                    # "Co-Founder & CTO" ranks as CTO: the best title in the line wins
                    best = min(r for r, p in LADDER if re.search(rf"\b(?:{p})\b", m["title"], re.I))
                    found.setdefault(m["name"], {"name": m["name"], "title": m["title"].strip(),
                                                 "rank": best, "url": url})
    return sorted(found.values(), key=lambda c: c["rank"])


def pick_contact(contacts, headcount, pages=None):
    early = bool(headcount and headcount < 50)
    eligible = [c for c in contacts if c["rank"] >= 3] if early else contacts
    if not eligible:
        return None, early
    chosen = dict(eligible[0], email=None)
    first = chosen["name"].split()[0].lower()
    for page in (pages or {}).values():
        for link in page["links"]:
            if link.lower().startswith("mailto:") and first in link.lower():
                chosen["email"] = link[7:].split("?")[0]  # published only, never guessed
    return chosen, early


NUMBER = r"(\d{1,3}(?:,\d{3})+|\d+)"


def headcount_of(pages, company=None):
    """Only a first-person statement counts: "Deel has 1,000+ employees" (a customer) and
    "whether you're moving 100 people" (a sales line) are not this company's headcount."""
    own = re.compile(rf"\b(we|we're|we are|our){'|' + re.escape(company) if company else ''}\b", re.I)
    size = re.compile(rf"team of {NUMBER}\b|\b{NUMBER}\+? (?:employees|people|team members|staff)\b", re.I)
    for page in pages.values():
        for s in sentences(page["text"]):
            m = size.search(s)
            if m and own.search(s) and not re.search(r"\b(customers?|clients?|users?|you|your)\b", s, re.I):
                n = int((m.group(1) or m.group(2)).replace(",", ""))
                if n > 0:
                    return n
    return None




# ---------- the research loop: the Session 2 Evidence Map ("The Evidence Map - Sprinto") ----------
# Judgment: can I decide whether this company fits the ICP? Each question: the pages that answer it,
# how many fetches it is worth, what happens if it stays unanswered, and whether one answer ends it all.
EVIDENCE_MAP = [
    {"key": "certified", "question": "Already certified?", "data": "a named certification, or a trust page",
     "pages": ("security", "trust"), "limit": 1, "unanswered": "treat as not certified, flag it",
     "short_circuit": "YES: disqualify and stop"},
    {"key": "b2b_saas", "question": "B2B SaaS?", "data": "a product description naming a business buyer",
     "pages": ("product", "platform", "solutions", "about", "company"), "limit": 1,
     "unanswered": "manual review", "short_circuit": "NO: disqualify and stop"},
    {"key": "stage", "question": "Right stage?",
     "data": "funding stage named, five or more open roles, or an enterprise tier on the pricing page",
     "pages": ("careers", "jobs", "pricing", "plans", "customers"), "limit": 2,
     "unanswered": "qualify at lower rank, flagged", "short_circuit": None},
]
# with the fetches the map leaves (4 beyond the homepage in all): Rubric 2 signals and the Rubric 3 contact
EXTRA = [("compliance_intent", ("careers", "jobs")), ("enterprise_pressure", ("customers", "pricing", "enterprise")),
         ("contact", ("team", "leadership", "about", "company"))]
EXTRA_PATHS = [(p, {q["key"]}) for q in EVIDENCE_MAP for p in q["pages"]] + \
              [(p, {k}) for k, ps in EXTRA for p in ps]  # every path prefix the loop may read


def answers(facts, read, stage_ev):
    """Each Evidence Map question: "yes", "no" or None (unanswered), decided in code from filled fields."""
    return {"certified": "yes" if facts["certified"] else "no" if read & {"security", "trust"} else None,
            "b2b_saas": "yes" if facts["b2b_saas"] else "no" if facts["not_b2b"] else None,
            "stage": "yes" if stage_ev else None}


def research(domain, base=None, headcount=None, name=None, known=(), news_stage=None):
    """Run the scraper loop for one company and return a lead record. `known`: fields already
    supplied by another source (funding news gives "growth"); news_stage: the round named in the news."""
    from . import jobs
    domain = domain_of(domain)
    site = Site(domain, base)
    telemetry = {"pages": [], "failures": [], "extra_fetches": 0, "cap": MAX_EXTRA, "stopped": "", "loop": []}
    board, job_list, job_tried = None, [], False

    def facts_now():
        f = extract({**site.pages, **jobs.as_pages(job_list)}, company)
        for k, v in jobs.signals(job_list, board[1] if board else "").items():
            f["signals"][k] = f["signals"][k] or v
        return f

    def stage_now(f):
        named = f["stage"] or ({"value": news_stage, "url": "funding news"} if news_stage else None)
        return stage_evidence({**site.pages, **jobs.as_pages(job_list)}, named, len(job_list))
    lead = {"id": domain, "domain": domain, "company": name or domain.split(".")[0].title(),
            "source": "live_scrape", "telemetry": telemetry,
            "scraped_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}

    def read(url):
        try:
            site.read(url)
            telemetry["pages"].append(url)
        except ScrapeError as e:
            telemetry["failures"].append({"url": url, "reason": str(e)})
            return str(e)

    for attempt in (1, 2):
        try:
            site.load_robots()
            first_error = read(site.base)
        except ScrapeError as e:
            first_error = str(e)
            telemetry["failures"].append({"url": site.base, "reason": first_error})
        # some sites answer only on www (no apex DNS, or a certificate for www only)
        if attempt == 1 and first_error and not base and re.search(r"dns_failed|network_error|SSL", first_error):
            site = Site(domain, f"https://www.{domain}/")
            continue
        break

    company = domain.split(".")[0]
    used, spent = set(), {q["key"]: 0 for q in EVIDENCE_MAP}  # path prefixes read; fetches per question
    while not first_error:
        facts = facts_now()
        a = answers(facts, used, stage_now(facts))
        if a["certified"] == "yes":
            telemetry["stopped"] = "short-circuit: already certified (Evidence Map: disqualify and stop)"
            break
        if not board:  # the company's own Greenhouse / Lever board, linked from a page read
            board = next(filter(None, (jobs.board_of(p["links"], u) for u, p in site.pages.items())), None)
        links = {}
        for p in list(site.pages.values()):
            for l in p["links"]:
                l = urllib.parse.urljoin(site.base, l)
                anchor = urllib.parse.urlsplit(l).fragment.lower()  # /platform#security-standards
                l = l.split("#")[0].split("?")[0]
                if l.startswith(("http://", "https://")) and domain_of(l) == domain and l not in site.pages:
                    segs = [s for s in urllib.parse.urlsplit(l).path.lower().split("/") if s][:2]
                    segs += [anchor] if anchor else []
                    # match on the first or second segment (/company/about); prefer the shortest path
                    for path, _ in EXTRA_PATHS:
                        if path not in used and any(s.startswith(path) for s in segs):
                            if path not in links or len(segs) < links[path][0]:
                                links[path] = (len(segs), l)
        # a "no" on B2B SaaS may still be the homepage's consumer page: its one fetch looks for a business buyer
        if a["b2b_saas"] == "no" and (spent["b2b_saas"] >= 1 or not any(p in links for p in EVIDENCE_MAP[1]["pages"])):
            telemetry["stopped"] = "short-circuit: not B2B SaaS (Evidence Map: disqualify and stop)"
            break
        if telemetry["extra_fetches"] >= MAX_EXTRA:
            open_q = [q["question"] for q in EVIDENCE_MAP if a[q["key"]] is None]
            telemetry["stopped"] = f"limit reached ({MAX_EXTRA} pages)" + (f", unanswered: {', '.join(open_q)}" if open_q else "")
            break
        pick, why = None, None
        for q in EVIDENCE_MAP:  # the map's questions first, in its order, each within its own limit
            if a[q["key"]] in (None, "no") and not (q["key"] == "certified" and a["certified"] == "no") \
                    and spent[q["key"]] < q["limit"]:
                if q["key"] == "stage" and board and not job_tried:
                    pick, why = "board", q["key"]  # one request: every open role (count, titles, text)
                    break
                path = next((p for p in q["pages"] if p in links), None)
                if path:
                    pick, why = path, q["key"]
                    break
        if not pick:  # map settled as far as it can be: spend what is left on Rubric 2 and Rubric 3 fields
            contacts = find_contacts(site.pages, company)
            for field, paths in EXTRA:
                missing = not contacts if field == "contact" else not facts["signals"].get(field)
                if missing and field == "compliance_intent" and board and not job_tried:
                    pick, why = "board", field
                    break
                path = next((p for p in paths if p in links), None) if missing else None
                if path:
                    pick, why = path, field
                    break
        if not pick:
            open_q = [q["question"] for q in EVIDENCE_MAP if a[q["key"]] is None]
            telemetry["stopped"] = ("no page left for: " + ", ".join(open_q)) if open_q else \
                "enough evidence: every Evidence Map question answered"
            break
        telemetry["extra_fetches"] += 1
        if why in spent:
            spent[why] += 1
        if pick == "board":
            job_tried = True
            telemetry["loop"].append(f"{why} -> job board")
            try:
                job_list = jobs.read_board(board[0])
                telemetry["pages"].append(f"{board[1]} (job board: {len(job_list)} roles)")
            except ScrapeError as e:
                telemetry["failures"].append({"url": board[0], "reason": str(e)})
            continue
        used.add(pick)
        telemetry["loop"].append(f"{why} -> /{pick}")
        read(links[pick][1])

    facts = facts_now()
    st = stage_now(facts)
    lead["jobs"] = {"board": board[1], "roles": len(job_list)} if job_list else None
    lead["headcount"] = headcount or headcount_of(site.pages, company)
    contact, early = pick_contact(find_contacts(site.pages, company), lead["headcount"], site.pages)
    total, rows = score(facts["signals"])
    lead.update(score=total, breakdown=rows, band=band(total), contact=contact, early_rule=early,
                stage=facts["stage"]["value"] if facts["stage"] else news_stage,
                certified=facts["certified"], cert_badge=facts["cert_badge"], b2b_saas=facts["b2b_saas"],
                not_b2b=facts["not_b2b"], stage_evidence=st,
                cert_checked=bool(facts["certified"] or used & {"security", "trust"}))
    finalise(lead, failed=first_error)
    return lead


def evidence_map(lead):
    """The three answers as the lead card shows them: question, answer, evidence, what happens next."""
    st = lead.get("stage_evidence") or ({"answer": f"funding stage named: {lead['stage']}", "url": "funding news"}
                                        if lead.get("stage") else None)
    cert, badge = lead.get("certified"), lead.get("cert_badge")
    ev = lambda v: v if isinstance(v, dict) else {}  # demo records store True, not a quote
    b2b, not_b2b = lead.get("b2b_saas"), lead.get("not_b2b")
    return [
        {"question": "Already certified?", "answer": "yes" if cert else "possibly" if badge else
         "no" if lead.get("cert_checked") else "unanswered",
         "evidence": ev(cert or badge).get("quote", ""), "url": ev(cert or badge).get("url", ""),
         "then": "disqualified" if cert else "human check of the trust page" if badge else
         "" if lead.get("cert_checked") else "treated as not certified, flagged"},
        {"question": "B2B SaaS?", "answer": "yes" if b2b else "no" if not_b2b else "unanswered",
         "evidence": ev(b2b or not_b2b).get("quote", ""), "url": ev(b2b or not_b2b).get("url", ""),
         "then": "" if b2b else "disqualified" if not_b2b else "manual review"},
        {"question": "Right stage?", "answer": "yes" if st else "unanswered",
         "evidence": (st or {}).get("answer", ""), "url": (st or {}).get("url", ""),
         "then": "" if st else "qualifies at lower rank, flagged"},
    ]


def finalise(lead, failed=None):
    """Apply the Evidence Map's short-circuits and fallbacks, then decide ICP fit. ICP fit is what
    unlocks Hunter.io and drafting (components map: contacts only after "enough evidence")."""
    flags = []
    if failed:
        lead["band"] = "scrape_failed"
        flags.append(f"Scrape failed: {failed}. Needs manual research.")
    elif lead.get("certified"):
        lead["band"] = "drop"
        flags.append("Already certified: disqualified.")
    elif lead.get("stage") and lead["stage"] not in ("Series A", "Series B", "Series C"):
        lead["band"] = "drop"
        flags.append(f"{lead['stage']} is outside Series A to C.")
    elif lead.get("not_b2b") and not lead.get("b2b_saas") and "b2b_saas" in lead:
        lead["band"] = "drop"
        what = "describes hardware" if lead["not_b2b"].get("why") == "hardware" else "sells to people"
        flags.append(f"Not B2B SaaS: disqualified (the site {what}: “{lead['not_b2b']['quote'][:120]}”).")
    else:
        hold = []
        if lead.get("cert_badge"):
            b = lead["cert_badge"]
            hold.append(f"Possibly certified (“{b['quote']}” on {b['url']}): check their trust page; drop if certified.")
        if not lead.get("b2b_saas"):
            hold.append("B2B SaaS not confirmed (no sentence names a business buyer): manual review.")
        flags += hold
        if hold and lead["band"] == "qualify":
            lead["band"] = "review"
        if not (lead.get("stage_evidence") or lead.get("stage")):
            flags.append("Right stage not confirmed (no funding stage, 5+ open roles or enterprise tier): ranked lower.")
        if "cert_checked" in lead and not lead.get("cert_checked") and not lead.get("cert_badge"):
            flags.append("No /security or /trust page to check: treated as not certified.")
    if not failed:
        if not lead.get("contact"):
            flags.append("No decision-maker found: human triage. Do not go lower than the ladder.")
        elif not lead["contact"].get("email"):
            flags.append("Contact email not published: add a verified address before real outreach.")
    lead["flags"] = flags
    confirmed = bool(lead.get("b2b_saas")) or "b2b_saas" not in lead  # older records: no map was run
    lead["icp"] = {
        "fit": lead["band"] in ("qualify", "review") and confirmed and not lead.get("cert_badge"),
        "stage_confirmed": bool(lead.get("stage_evidence") or lead.get("stage")),
    }
    lead["evidence_map"] = evidence_map(lead)
    return lead
