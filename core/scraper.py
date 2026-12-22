"""Live, polite, public-pages-only scraper (standard library).

request -> parse -> clean -> extract -> (loop: fetch more only if a field is empty)

Hard rules: obeys robots.txt; never logs in; never solves or works around a
CAPTCHA or bot wall; never touches LinkedIn; refuses private network addresses;
at most MAX_EXTRA pages beyond the homepage; records why anything failed.
"""
import html.parser
import http.client
import ipaddress
import os
import re
import socket
import ssl
import time
import urllib.parse
import urllib.robotparser

USER_AGENT = os.getenv("SCRAPER_UA", "SprintoControlTowerBot/1.0 (student project; respects robots.txt)")
MAX_EXTRA = 4
DELAY = float(os.getenv("SCRAPER_DELAY", "1.5"))
MAX_BYTES = 2_000_000
BLOCKED_HOSTS = ("linkedin.com",)
# only for the test-suite, which serves a fixture site on 127.0.0.1
ALLOW_PRIVATE = os.getenv("SCRAPER_ALLOW_PRIVATE") == "1"


class ScrapeError(Exception):
    pass


def domain_of(value):
    value = (value or "").strip().lower()
    if "://" not in value:
        value = "https://" + value
    host = urllib.parse.urlsplit(value).hostname or ""
    return host[4:] if host.startswith("www.") else host


def _resolve(host, port):
    """Resolve once and return a public IP, so the address checked is the one used."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ScrapeError("dns_failed")
    ips = [i[4][0] for i in infos]
    if not ALLOW_PRIVATE and any(not ipaddress.ip_address(ip.split("%")[0]).is_global for ip in ips):
        raise ScrapeError("private_address_refused")
    return ips[0]


def _get_once(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ScrapeError("bad_url")
    host = parts.hostname
    if any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS):
        raise ScrapeError("linkedin_not_allowed")
    https = parts.scheme == "https"
    port = parts.port or (443 if https else 80)
    ip = _resolve(host, port)
    proxy = os.getenv("HTTPS_PROXY") if https else None
    if https:
        ctx = ssl.create_default_context()
        conn = http.client.HTTPSConnection(host, port, timeout=15, context=ctx)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=15)
    if proxy:  # corporate proxy: it does its own resolution
        p = urllib.parse.urlsplit(proxy)
        conn = http.client.HTTPSConnection(p.hostname, p.port, timeout=15, context=ctx)
        conn.set_tunnel(host, port)
    else:  # pin the checked IP, keep the hostname for TLS and Host
        conn._create_connection = lambda addr, *a, **k: socket.create_connection((ip, port), *a, **k)
    try:
        path = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
        conn.request("GET", path, headers={"User-Agent": USER_AGENT,
                                           "Accept": "text/html,text/plain;q=0.9"})
        res = conn.getresponse()
        body = res.read(MAX_BYTES)
        return res.status, dict((k.lower(), v) for k, v in res.getheaders()), body
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise ScrapeError(f"network_error:{type(e).__name__}")
    finally:
        conn.close()


def fetch(url, allow=lambda u: True):
    """GET with checked redirects. Returns (final_url, text)."""
    for _ in range(5):
        if not allow(url):
            raise ScrapeError("robots_disallowed")
        status, headers, body = _get_once(url)
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            url = urllib.parse.urljoin(url, headers["location"])
            continue
        head = body[:5000].lower()
        if status in (403, 429, 503) or b"cf-challenge" in head or b"captcha" in head:
            raise ScrapeError(f"bot_wall_or_rate_limit:{status}")  # stop; respect the barrier
        if status == 401:
            raise ScrapeError("login_wall")
        if status != 200:
            raise ScrapeError(f"http_{status}")
        ctype = headers.get("content-type", "text/html")
        if "text/" not in ctype and "xml" not in ctype and "json" not in ctype:  # json: public job-board APIs
            raise ScrapeError("non_text_content")
        charset = re.search(r"charset=([\w-]+)", ctype)
        try:
            return url, body.decode(charset.group(1) if charset else "utf-8", "replace")
        except LookupError:
            return url, body.decode("utf-8", "replace")
    raise ScrapeError("too_many_redirects")


class _Page(html.parser.HTMLParser):
    SKIP = {"script", "style", "nav", "footer", "noscript", "svg", "form", "template", "iframe"}
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "section", "article", "br", "tr", "td", "header", "main", "ul"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = []
        self.chunks, self.footer, self.links = [], [], []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)
        if tag in self.SKIP:
            self.skip.append(tag)
        if tag in self.BLOCK:
            self.chunks.append("\n")

    def handle_endtag(self, tag):
        if tag in self.skip:
            while self.skip and self.skip.pop() != tag:
                pass
        if tag in self.BLOCK:
            self.chunks.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.chunks.append(data)
        elif "footer" in self.skip and not set(self.skip) & {"script", "style", "noscript", "svg", "template"}:
            self.footer.append(data)  # certifications often live in the footer; CSS and JS do not


SHORT_KEEP = re.compile(r"SOC ?2|ISO ?27001|GDPR|HIPAA|certif|attestation|Series [A-C]|CISO|CTO|CEO|Founder|Head of|VP |Director|engineer|compliance|security|enterprise|SSO"
                        r"|team of \d|\d[\d,]*\+? (?:employees|people|team members|staff)\b", re.I)  # eval ICP-23: short headcount lines
TITLE_LINE = re.compile(r"^(?:Co[- ]?)?Founder|^CEO|^CTO|^CISO|^Chief |^Head of|^VP|^Director", re.I)
PERSON = re.compile(r"[A-Z][a-z'\-]+(?: [A-Z][a-z'\-]+){1,2}")


def clean(markup, max_words=1500):
    page = _Page()
    try:
        page.feed(markup)
    except Exception:
        raise ScrapeError("parse_failed")
    seen, lines, words = set(), [], 0
    raws = [" ".join(r.split()) for r in "".join(page.chunks).split("\n")]
    raws = [r for r in raws if r]
    for i, line in enumerate(raws):
        n = len(line.split())
        # a short "Jane Doe" line is kept only when the next line is a job title (team pages)
        name_above_title = PERSON.fullmatch(line) and i + 1 < len(raws) and TITLE_LINE.search(raws[i + 1])
        # drop fragments under 8 words unless they carry a signal; drop duplicates
        if line.lower() in seen or (n < 8 and not SHORT_KEEP.search(line) and not name_above_title):
            continue
        seen.add(line.lower())
        lines.append(line)
        words += n
        if words >= max_words:  # about 2,000 tokens
            break
    footer = " ".join(" ".join(page.footer).split())[:500]
    return "\n".join(lines), footer, page.links


class Site:
    """One company's site: robots, cache, delay."""

    def __init__(self, domain, base=None):
        self.domain = domain
        self.base = base or f"https://{domain}/"
        self.robots = None
        self.last = 0.0
        self.pages = {}

    def _wait(self):
        gap = DELAY - (time.time() - self.last)
        if gap > 0:
            time.sleep(gap)
        self.last = time.time()

    def _allowed(self, url):
        return self.robots is None or self.robots.can_fetch(USER_AGENT, url)

    def load_robots(self):
        self._wait()
        try:
            _, text = fetch(urllib.parse.urljoin(self.base, "/robots.txt"))
        except ScrapeError as e:
            if str(e) in ("http_404", "http_410"):
                return
            raise ScrapeError(f"robots_unreadable:{e}")  # when unsure, do not crawl
        self.robots = urllib.robotparser.RobotFileParser()
        self.robots.parse(text.splitlines())

    def read(self, url):
        self._wait()
        final, markup = fetch(url, self._allowed)
        if domain_of(final) != self.domain and not domain_of(final).endswith("." + self.domain):
            raise ScrapeError("redirected_off_site")
        text, footer, links = clean(markup)
        if len(text.split()) < 8:  # thin is fine (the loop fetches more); empty is not
            raise ScrapeError("empty_shell_needs_browser" if "<script" in markup.lower() else "no_readable_text")
        self.pages[final] = {"text": text, "footer": footer, "links": links}
        return self.pages[final]
