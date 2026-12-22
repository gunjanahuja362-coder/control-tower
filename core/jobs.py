"""Rubric 2 hiring evidence from a company's own public job board (Greenhouse or Lever).

Only a board the company itself links to is read, never a guessed one. One request returns every
open role with its description, through the job board's public API (no login, robots.txt obeyed).
It counts as one of the research loop's extra fetches. Job text is untrusted data.
"""
import html
import json
import re
import urllib.parse

from .scraper import ScrapeError, Site, clean, fetch

BOARDS = [
    (re.compile(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([\w-]+)", re.I),
     "https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true"),
    (re.compile(r"jobs\.(?:eu\.)?lever\.co/([\w-]+)", re.I), "https://api.lever.co/v0/postings/{}?mode=json"),
]
MAX_JOBS = 40
# an open role that is itself compliance or security work: Rubric 2 "active compliance intent"
INTENT_TITLE = re.compile(r"\b(compliance|GRC|governance|risk (?:and|&) compliance|information security|infosec"
                          r"|security (?:engineer|analyst|manager|lead|officer|architect)|head of security|CISO"
                          r"|privacy (?:counsel|officer|manager|engineer)|internal audit)\b", re.I)
# selling to enterprises: Rubric 2 "enterprise buyer pressure" (a quoted role, verify)
ENTERPRISE_TITLE = re.compile(r"\benterprise (?:account executive|sales|AE|account manager|customer success)\b"
                              r"|\b(?:sales|solutions) engineer\b", re.I)


def board_of(links, base=""):
    """(api_url, board_url) for the first Greenhouse or Lever board among the links, or None."""
    for link in links:
        link = urllib.parse.urljoin(base, link)
        for rx, api in BOARDS:
            m = rx.search(link)
            if m and m.group(1).lower() not in ("embed", "v1", "jobs"):
                return api.format(m.group(1)), link
    return None


def parse(data):
    """Greenhouse {"jobs": [...]} or Lever [...] -> [{title, url, text}]."""
    rows = data.get("jobs", []) if isinstance(data, dict) else data if isinstance(data, list) else []
    out = []
    for j in rows[:MAX_JOBS]:
        if not isinstance(j, dict):
            continue
        title = str(j.get("title") or j.get("text") or "").strip()
        url = str(j.get("absolute_url") or j.get("hostedUrl") or "")
        body = html.unescape(str(j.get("content") or j.get("descriptionPlain") or j.get("description") or ""))
        try:
            text = clean(body, max_words=600)[0] if "<" in body else " ".join(body.split()[:600])
        except ScrapeError:
            text = ""
        if title:
            out.append({"title": title, "url": url, "text": text})
    return out


def read_board(api_url):
    host = urllib.parse.urlsplit(api_url).hostname
    site = Site(host, f"https://{host}/")
    site.load_robots()
    site._wait()
    _, body = fetch(api_url, site._allowed)
    try:
        return parse(json.loads(body))
    except ValueError:
        raise ScrapeError("job_board_not_json")


def as_pages(jobs):
    """Job posts as pages, so the same Rubric 2 patterns (and certification claims) apply to them."""
    return {j["url"] or f"job:{i}": {"text": f"{j['title']}\n{j['text']}", "footer": "", "links": []}
            for i, j in enumerate(jobs)}


def signals(jobs, board_url):
    """Evidence from role titles and the size of the board. Each quote names the role."""
    out = {}
    intent = next((j for j in jobs if INTENT_TITLE.search(j["title"])), None)
    if intent:
        out["compliance_intent"] = {"quote": f"Open role: {intent['title']}", "url": intent["url"] or board_url}
    ent = next((j for j in jobs if ENTERPRISE_TITLE.search(j["title"])), None)
    if ent:
        out["enterprise_pressure"] = {"quote": f"Open role: {ent['title']} (selling to enterprises: verify the "
                                               "security-review angle)", "url": ent["url"] or board_url}
    if len(jobs) >= 5:
        more = "+" if len(jobs) >= MAX_JOBS else ""
        out["growth"] = {"quote": f"{len(jobs)}{more} open roles on the public job board", "url": board_url}
    return out
