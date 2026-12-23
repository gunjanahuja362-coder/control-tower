"""Live lead discovery from public funding-news RSS feeds (standard library).

feed -> funding headline -> company, amount, round -> article -> company domain -> (research)

Rules kept here: robots.txt is obeyed for feeds and articles (the scraper's fetcher is reused);
a domain is taken only from a link in the article whose hostname matches the company's name,
never guessed; existing customers are skipped before anything is fetched about them; seed and
pre-Series A rounds are skipped (Rubric 1). Headlines are untrusted text, used only as data.
"""
import datetime
import email.utils
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET

from . import drafting
from .scraper import ScrapeError, Site, domain_of, fetch

# Checked 21 Dec 2026: public feeds that parse and whose robots.txt allows us. Not used: Google News
# RSS and tech.eu (robots.txt disallows), finsmes.com and techfundingnews.com (403), venturebeat (429),
# Dealroom (account needed), inc42's funding tag feed (serves 2022 stories). Override with FUNDING_FEEDS.
DEFAULT_FEEDS = ["https://techcrunch.com/tag/funding/feed/", "https://techcrunch.com/category/startups/feed/",
                 "https://techcrunch.com/category/fintech/feed/", "https://siliconangle.com/feed/",
                 "https://www.eu-startups.com/feed/", "https://inc42.com/feed/",
                 "https://yourstory.com/category/funding/feed", "https://entrackr.com/rss",
                 "https://economictimes.indiatimes.com/tech/funding/rssfeeds/78570540.cms",
                 # added 22 Dec 2026 (owner: "multiple sources", at least 5 ICP-fit a run): EU-Startups'
                 # funding category and GeekWire (robots.txt allows both), plus older pages of the open
                 # WordPress feeds, which reach back weeks to months. Measured that day: 34 companies pass
                 # Rubric 1 across these, against 10 to 14 from first pages only. Not usable: thesaasnews
                 # (bad certificate), Tech in Asia, SaaStr, GlobeNewswire, Business Wire (403), Finextra
                 # and inc42 page 2 (robots.txt disallows), PR Newswire (TLS refused).
                 "https://www.eu-startups.com/category/fundin/feed/", "https://www.geekwire.com/feed/"] + \
    [f"{u}?paged={n}" for n in range(2, 6) for u in (
        "https://techcrunch.com/tag/funding/feed/", "https://techcrunch.com/category/startups/feed/",
        "https://siliconangle.com/feed/", "https://www.eu-startups.com/category/fundin/feed/")] + \
    [f"https://entrackr.com/rss?page={n}" for n in range(2, 5)]
MAX_AGE_DAYS = int(os.getenv("FUNDING_MAX_AGE_DAYS", "548"))  # Rubric 1: funded in the last 18 months
SHORTLIST = 10  # Rubric 1: many -> 10 companies a day
# Rubric 1 "B2B software or SaaS", judged from the funding news (title + summary)
B2B_STRONG = re.compile(r"\b(SaaS|B2B|software|APIs?|enterprises?|infrastructure|developers?|dev ?tools|cybersecurity"
                        r"|compliance|workflow|for (?:businesses|companies|banks|lenders|insurers|hospitals|retailers"
                        r"|brands|merchants|teams|sales teams|finance teams|HR teams|utilities|manufacturers))\b", re.I)
B2B_WEAK = re.compile(r"\b(platform|AI|agents?|agentic|cloud|automat\w+|analytics|data|operating system|fintech"
                      r"|regtech|insurtech|healthtech|martech|HR ?tech|legaltech|proptech|security)\b", re.I)
CONSUMER = re.compile(r"\b(D2C|DTC|consumer|brand|food|snacks?|beverages?|dairy|restaurants?|cafe|bakery|apparel"
                      r"|fashion|jewel\w*|cosmetic\w*|beauty|skincare|pet ?care|packaging|hotels?|travel|electric "
                      r"(?:vehicles?|scooters?|two-wheelers?)|EVs?|aerospace|drones?|satellites?|robot\w*|manufactur\w*"
                      r"|agri\w*|farm\w*|diamonds?|toys?|gaming|school|coaching|grocery|quick commerce|NBFC"
                      r"|marine|boats?|semiconductor\w*|chips?|biotech|pharma\w*|clinics?|diabetes|newsletter"
                      # added 22 Dec 2026 after the live runs let these through on a bare "AI" / "insurtech":
                      r"|defen[cs]e|military|battlefield|weapons?|warehous\w*|logistics|fulfil\w*|3PL|supply chain"
                      r"|patients?|hospital chain|healthcare (?:startup|services|provider)|metabolic|fitness|wellness"
                      r"|insurance (?:policies|for (?:cars?|bikes?|you))|car insurance|health insurance|IPO|DRHP"
                      r"|real estate|housing|students?|K-12|edtech|ride-?hailing|mobility|hardware|devices?)\b", re.I)
# "Software for businesses", named: without one of these a weak word (AI, platform, insurtech) is not enough
BUSINESS_BUYER = re.compile(r"\b(?:(?i:B2B|SaaS|enterprises?|businesses|companies|organi[sz]ations|banks|lenders"
                            r"|insurers|merchants|retailers|developers|engineering teams|employers|CFOs?|CISOs?"
                            r"|(?:sales|finance|security|compliance|legal|procurement|operations|revenue|support) teams?)"
                            r"|IT teams?|HR teams?)\b")


PUBLIC = re.compile(r"\b(IPO|DRHP|initial public offering|listed on (?:the )?(?:NSE|BSE|NYSE|Nasdaq)|goes public|going public"
                    r"|public listing|SPAC)\b", re.I)


def rubric1(event, age_days, excluded):
    """Rubric 1 gate on a funding event. Returns (passes, reason): the reason is shown either way."""
    text = f"{event.get('headline', '')} {event.get('description', '')}"
    if excluded:
        return False, "Existing Sprinto customer (public case study): never researched."
    if age_days is not None and age_days > MAX_AGE_DAYS:
        return False, f"Funded more than 18 months ago ({age_days} days)."
    if PUBLIC.search(text) and event["stage"] not in ("Series A", "Series B", "Series C"):  # eval ICP-09: an IPO is a hard reject even when the news also says SaaS
        return False, f"Public or listing company (the news says “{PUBLIC.search(text).group(0)}”): outside Series A to C."
    if event["stage"] == "Seed":
        return False, "Seed / pre-Series A: outside Series A to C."
    if (event["stage"] or "Series A") > "Series C":
        return False, f"{event['stage']}: later than Series C."
    if not event["stage"] and (event["usd_m"] or 0) >= MEGA_ROUND_USD_M:
        return False, f"Round of about ${event['usd_m']:.0f}M with no round named: almost always later than Series C."
    if not event["stage"] and event["usd_m"] is not None and event["usd_m"] < 3:
        return False, f"Round of about ${event['usd_m']}M with no round named: likely seed."
    text = re.sub(re.escape(event.get("company") or "\0"), " ", text, flags=re.I)  # "Savitar Enterprises" is a name
    strong, consumer = B2B_STRONG.search(text), CONSUMER.search(text)
    if consumer and not strong:
        return False, f"Not B2B software (the news says “{consumer.group(0)}”)."
    weak = B2B_WEAK.search(text)
    if not strong and not weak:
        return False, "Not identifiable as B2B software from the news."
    stage = event["stage"] or "round not named (size fits Series A to C)"
    if consumer or not (strong or BUSINESS_BUYER.search(text)):
        # vague ("AI platform") or mixed ("healthcare infrastructure"): the Evidence Map's "B2B SaaS?"
        # question settles it on the homepage, and a NO there disqualifies (scoring.research)
        hint = f"“{(strong or weak).group(0)}” but also “{consumer.group(0)}”" if consumer else f"only “{weak.group(0)}”"
        return True, f"{stage}; B2B software to confirm on the homepage (the news says {hint})."
    return True, f"{stage}; B2B software (“{(strong or weak).group(0)}” in the news)."
VERB = r"(?:raises|raised|secures|secured|bags|bagged|lands|closes|nets|picks up|gets|grabs|mops up)"
AMOUNT = r"(?:US\$|\$|₹|Rs\.?\s?|INR\s?|USD\s?|€|£)\s?[\d.,]+\s?(?:Mn|M|Million|Cr|Crore|Bn|B|Billion|K|Lakh)?"
FUNDING = re.compile(rf"^(?P<company>.{{2,80}}?)\s+{VERB}\s+(?P<amount>{AMOUNT})", re.I)
# who is raising is not a company raising for itself: funds, VCs, governments
NOT_A_COMPANY = re.compile(r"\b(fund|funds|venture capital|VCs?|investors|ventures|capital partners|LPs|former"
                           r"|govt|government|state|price)\b|\bcapital$", re.I)
# the story is not a company raising for itself: "to shut down after failing to raise",
# "closes $60M fund to back startups", "raises $880M for late-stage startups"
NOT_A_RAISE = re.compile(rf"\b(shut|shuts|shutting|layoffs?|fail\w*)\b|{AMOUNT}\s+(?:\w+\s)?fund\b"
                         r"|\b(to back|to invest in|for (?:[\w-]+\s){0,2}startups|across \d+ (?:new )?funds)\b", re.I)
# "Blume-Backed X", "Exclusive: X", "Healthtech Startup X", "Pet care brand X" -> "X"
PREFIXES = [r"^\[[^\]]*\]\s*", r"^(exclusive|breaking|funding alert|update)\s*[:|-]\s*",
            r"^.{0,40}?[- ]backed\s+", r"^[\w-]+[- ]based\s+",
            r"^(?:[\w’'-]+\s){0,4}(?:startup|platform|company|firm|maker|provider|unicorn|player|brand)\s+"]
# words after the name: "DeepSeek reportedly raises", "Instinct has raised"
SUFFIXES = r"\s+(?:reportedly|has|have|is|just|officially|now|also|today)$"
# a sector word before a longer name: "Fintech Karbon Card" -> "Karbon Card"
SECTOR = r"^(?:\w*tech|SaaS|AI|D2C|B2B|B2C|deep ?tech|EV|Web3|crypto)\s+(?=\S+\s+\S+)"  # 2+ words must remain
STAGE = [(re.compile(r"\bpre-?Series\s+A\b|\bpre-?seed\b|\bseed\b|\bangel\b", re.I), lambda m: "Seed"),
         (re.compile(r"\bSeries\s+([A-K])\b", re.I), lambda m: "Series " + m.group(1).upper())]
SAAS_HINT = re.compile(r"\b(SaaS|B2B|software|platform|API|enterprise|AI|cloud|automation|fintech|infra\w*"
                       r"|security|developer|data|analytics|HR ?tech|martech|regtech|insurtech|healthtech)\b", re.I)
# hosts that are never the company: news, social, app stores, investors' sites are not filtered
# here because the hostname must match the company name anyway
NOISE_HOSTS = re.compile(r"(linkedin|twitter|x\.com|facebook|instagram|youtube|google|apple|wikipedia|"
                         r"crunchbase|tracxn|medium|substack|wordpress|t\.co|bit\.ly)", re.I)


# Older pages of the same feeds, read only when new stories cannot fill the shortlist (funding up to 18
# months old is in the ICP). Pages 2-5 are in DEFAULT_FEEDS. Yield measured 23 Dec 2026, best first.
ARCHIVE = ["https://siliconangle.com/feed/?paged={n}", "https://techcrunch.com/category/startups/feed/?paged={n}",
           "https://techcrunch.com/category/enterprise/feed/?paged={n}",
           "https://techcrunch.com/category/security/feed/?paged={n}", "https://entrackr.com/rss?page={n}",
           "https://www.eu-startups.com/category/fundin/feed/?paged={n}"]
ARCHIVE_FROM = 6


def archive_feeds(page):
    return [] if os.getenv("FUNDING_FEEDS") else [u.format(n=page) for u in ARCHIVE]


def feeds():
    env = os.getenv("FUNDING_FEEDS", "")
    return [f.strip() for f in env.split(",") if f.strip()] or DEFAULT_FEEDS


def _text(node, tag):
    for child in node:
        if child.tag.split("}")[-1] == tag:
            return (child.text or "").strip() or child.get("href", "")
    return ""


def parse_feed(xml_text):
    """RSS <item> or Atom <entry> -> [{title, link, published, description}]."""
    root = ET.fromstring(xml_text.encode() if isinstance(xml_text, str) else xml_text)
    items = [n for n in root.iter() if n.tag.split("}")[-1] in ("item", "entry")]
    out = []
    for it in items:
        desc = re.sub(r"<[^>]+>", " ", _text(it, "description") or _text(it, "summary"))
        out.append({"title": " ".join(_text(it, "title").split()), "link": _text(it, "link"),
                    "published": _text(it, "pubDate") or _text(it, "published") or _text(it, "updated"),
                    "description": " ".join(desc.split())[:600]})
    return out


def funding_event(title, description=""):
    """A headline about one company raising a round, or None."""
    m = FUNDING.search(title or "")
    if not m:
        return None
    company = m.group("company").strip(" :|-–—'\"‘’“”")
    for p in PREFIXES:
        company = re.sub(p, "", company, flags=re.I).strip()
    company = re.sub(SUFFIXES, "", company, flags=re.I)
    company = re.sub(SECTOR, "", company, flags=re.I).strip()
    if not company or NOT_A_COMPANY.search(company) or NOT_A_RAISE.search(title) or len(company.split()) > 5 \
            or re.match(r"(how|why|what|when|inside|meet|after|as|this|these)\b", company, re.I):  # feature stories
        return None
    stage = None
    # the headline's round wins; the description may mention an earlier round ("after its seed round")
    for text, order in ((title, STAGE), (description, STAGE[::-1])):
        for rx, label in order:
            hit = rx.search(text or "")
            if hit and not (label(hit) != "Seed" and re.search(r"pre-?\s?$", text[:hit.start()], re.I)):
                stage = label(hit)
                break
        if stage:
            break
    amount = m.group("amount").strip()
    return {"company": company, "amount": amount, "usd_m": usd_millions(amount), "stage": stage,
            "saas_hint": bool(SAAS_HINT.search(f"{title} {description}"))}


MEGA_ROUND_USD_M = 200  # a round this large is almost always later than Series C


def usd_millions(amount):
    """Rough size of a round in US$ millions, for the mega-round filter only (never shown as a fact)."""
    m = re.search(r"([\d.,]+)\s?(Mn|M|Million|Cr|Crore|Bn|B|Billion|K|Lakh)?", amount, re.I)
    if not m:
        return None
    try:
        n = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = (m.group(2) or "").lower()
    inr = bool(re.search(r"₹|Rs|INR", amount))
    if inr:
        return round(n * {"cr": 0.12, "crore": 0.12, "lakh": 0.0012}.get(unit, 0.0000012), 2)
    return round(n * {"bn": 1000, "b": 1000, "billion": 1000, "k": 0.001}.get(unit, 1 if unit else 0.000001), 2)


def company_domain(company, links, news_domain):
    """The company's own site: a linked hostname whose name matches the company. Never a guess."""
    want = drafting.name_key(company)
    if len(want) < 3:
        return None
    for href in links:
        host = (urllib.parse.urlsplit(href).hostname or "").lower()
        d = domain_of(host)
        if not d or "." not in d or d == news_domain or d.endswith("." + news_domain) or NOISE_HOSTS.search(d):
            continue
        if drafting.name_key(d.split(".")[0]) == want:
            return d
    return None


STOPWORDS = set("""a an and the to of for in on at by with from its it as is are be this that into across over
under after before more most new raises raised secures bags lands closes funding round led series seed million
crore mn cr bn billion startup startups company platform help helps build building plans plan scale expand
expansion growth grow capital ventures investors investment valuation india indian us global first""".split())


def _distinctive(text, company):
    """Content words of a headline, minus the company's own name, money and filler."""
    name = set(re.findall(r"[a-z]{3,}", company.lower()))
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in STOPWORDS and w not in name}


TLDS = ("com", "ai", "io", "in")


def domain_candidates(company):
    """Addresses worth trying, most likely first: the name as written (Sugar.fit), the whole name
    squashed, the name without suffixes (Scribble Data -> scribble), and the first word of a long
    name (ASTRM Intelligence Labs -> astrm). At most 12 addresses."""
    if re.fullmatch(r"[\w-]+\.(ai|io|app|fit|co|com|in|so|dev|tech|xyz|me|health|club)", company, re.I):
        return [company.lower()]
    words = re.findall(r"[a-z0-9]+", company.lower())
    stems = ["".join(words), drafting.name_key(company)] + ([words[0]] if len(words) > 1 else [])
    out = []
    for stem in stems:
        for tld in TLDS:
            d = f"{stem}.{tld}"
            if len(stem) >= 4 and d not in out:
                out.append(d)
    return out[:12]


def _mentions(word, text):
    """The homepage repeats a news word, allowing a shared stem: insurtech ~ insurance."""
    return bool(re.search(rf"\b{word}", text) or (len(word) >= 6 and re.search(rf"\b{word[:5]}\w*", text)))


def probe_domain(company, headline, description=""):
    """Try the obvious domains for a company and accept one only if its homepage names the company
    AND repeats a distinctive word from the news (so absolute.com is not taken for an agritech called
    Absolute). Returns (domain, evidence) or (None, reason listing what was tried). Robots.txt and the
    address checks apply; a failed bare domain is retried once as www."""
    words = _distinctive(f"{headline} {description}", company)
    want = drafting.name_key(company)
    tried = []
    for d in domain_candidates(company):
        page, why = None, ""
        for base in (None, f"https://www.{d}/"):
            site = Site(d, base)
            try:
                site.load_robots()
                page = site.read(site.base)
                break
            except ScrapeError as e:
                why = str(e)
                if not re.search(r"dns_failed|network_error|SSL", why):
                    break  # robots.txt, 403 or an empty JS page: www will not differ
        if not page:
            if "dns_failed" not in why:  # an address that exists is worth showing the reviewer
                tried.append(f"{d} ({why})")
            continue
        text = " ".join(page["text"].split()[:1500]).lower()
        if want not in drafting.name_key(text[:3000]) and want not in re.sub(r"[^a-z0-9]", "", text):
            tried.append(f"{d} (does not name {company})")
            continue
        shared = sorted(w for w in words if _mentions(w, text))
        if shared:
            return d, f"Homepage names {company} and mentions “{', '.join(shared[:3])}” from the news."
        tried.append(f"{d} (names {company}, but nothing from the news matches: check it)")
    return None, ("No verified site. Tried: " + "; ".join(tried[:4]) + ". Add the domain." if tried
                  else "No matching site found: add the domain.")


def _published(value):
    try:
        return email.utils.parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError):
        try:
            return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat()
        except ValueError:
            return None


def discover(store, feed_urls=None, max_articles=70, max_probes=40, log=print):
    """Read the feeds, apply Rubric 1 and store every funding story in the "discovered" collection
    with one status: rejected (reason), needs_website, or shortlisted (has a verified domain).
    Never researches or sends."""
    found, sites, articles, probes = [], {}, 0, 0
    for url in feed_urls or feeds():
        news = domain_of(url)
        parts = urllib.parse.urlsplit(url)
        site = sites.setdefault(news, Site(news, f"{parts.scheme}://{parts.netloc}/"))
        try:
            if site.robots is None:
                site.load_robots()
            site._wait()
            _, text = fetch(url, site._allowed)
            items = parse_feed(text)
        except (ScrapeError, ET.ParseError) as e:
            log(f"{url}: feed failed ({e})")
            continue
        for item in items:
            event = funding_event(item["title"], item["description"])
            if not event:
                continue
            key = drafting.name_key(event["company"])
            if not key or store.get("discovered", key):
                continue  # seen before
            item["link"] = urllib.parse.urljoin(url, item["link"])
            row = dict(event, id=key, headline=item["title"], description=item["description"][:300],
                       url=item["link"], feed=url, published=_published(item["published"]), domain=None,
                       status="new", note="", found_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
            age = (datetime.datetime.now(datetime.timezone.utc)
                   - datetime.datetime.fromisoformat(row["published"])).days if row["published"] else None
            passes, why = rubric1(row, age, drafting.is_excluded(store, None, event["company"]))
            row["rubric1"] = why
            if not passes:
                row.update(status="rejected", note=f"Rubric 1: {why}")
            elif articles >= max_articles:
                row.update(status="needs_website", note="Article not read (per-run cap): add the website.")
            else:
                articles += 1
                try:
                    page = site.read(item["link"])
                    row["domain"] = company_domain(event["company"], page["links"], news)
                except ScrapeError as e:
                    row["note"] = f"Article not readable ({e})."
                if row["domain"]:
                    row["domain_evidence"] = "Linked from the news article."
                elif probes < max_probes:
                    probes += 1
                    row["domain"], found_why = probe_domain(event["company"], item["title"], item["description"])
                    row["domain_evidence" if row["domain"] else "note"] = found_why
                if row["domain"] and drafting.is_excluded(store, row["domain"], event["company"]):
                    row.update(status="rejected", note="Rubric 1: Existing Sprinto customer (by domain): never researched.")
                elif row["domain"]:
                    row.update(status="shortlisted", note="Passed Rubric 1; waiting for research.")
                else:
                    row.update(status="needs_website", note=row["note"] or "Passed Rubric 1, but the article does not link the company's site: add it.")
            store.put("discovered", key, row)
            found.append(row)
            log(f"{row['status']:<13} {row['company']} ({row['amount']}, {row['stage'] or 'round?'}) {row['domain'] or ''} {row['note']}")
    return found


def shortlist(store, n=SHORTLIST):
    """Rubric 1's shortlist: candidates with a verified site, newest funding first (the 18-month
    tie-breaker), not yet researched."""
    rows = [r for r in store.all("discovered") if r["status"] == "shortlisted"]
    return sorted(rows, key=lambda r: r.get("published") or "", reverse=True)[:n]


def apply_news(lead, event):
    """Use the funding headline as quoted evidence: it fills the funding stage and growth signal
    that company sites rarely state. Returns the lead with score and band recomputed."""
    from . import scoring
    lead["funding"] = {k: event.get(k) for k in ("headline", "url", "amount", "stage", "published")}
    if event.get("stage") and not lead.get("stage"):
        lead["stage"] = event["stage"]
    for row in lead.get("breakdown", []):
        if row["key"] == "growth" and not row["evidence"]:
            row["evidence"] = {"quote": event["headline"], "url": event["url"]}
            row["points"] = row["max"]
    lead["score"] = sum(r["points"] for r in lead.get("breakdown", []))
    if lead.get("band") != "scrape_failed":
        lead["band"] = scoring.band(lead["score"])
        scoring.finalise(lead)
    return lead
