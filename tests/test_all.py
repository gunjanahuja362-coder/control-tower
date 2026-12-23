"""python3 -m unittest discover -s tests   (no internet or keys needed)"""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for k in ("ANTHROPIC_API_KEY", "GMAIL_REFRESH_TOKEN", "SUPABASE_URL", "HTTPS_PROXY", "RESEND_API_KEY"):
    os.environ.pop(k, None)

import app  # noqa: E402
import seed  # noqa: E402
from core import discovery, drafting, hunter, jobs, metrics, scoring, scraper  # noqa: E402
from core.store import SQLiteStore  # noqa: E402

SITE = {
    "/robots.txt": "User-agent: *\nDisallow: /team\n",
    "/": "<nav>Home Pricing Login</nav><h1>Lending software platform for banks and fintech teams on AWS.</h1>"
         "<a href='/careers'>Careers</a><a href='/about'>About</a><a href='/team'>Team</a>"
         "<script>var secret='SOC 2 certified'</script>",
    "/careers": "<p>We raised a Series B and we're hiring a Compliance Manager to lead SOC 2 audit prep.</p>"
                "<p>Every bank runs a vendor security review before buying from us.</p>",
    "/about": "<p>We are a team of 120 people building the platform for lenders everywhere.</p>"
              "<p>Priya Sharma, Head of Compliance</p><a href='mailto:priya@127.0.0.1'>Email</a>",
    "/team": "<p>Should never be read because robots forbids this page entirely.</p>",
}


# shapes seen on real sites (Dec 2026): many job ads and customer stories, a security page
BUSY_SITE = {
    "/robots.txt": "User-agent: *\nAllow: /\n",
    "/": "<p>Contract software platform for legal teams at growing companies everywhere.</p>"
         + "".join(f"<a href='/careers/job-{i}'>Job</a><a href='/customers/story-{i}'>Story</a>" for i in range(4))
         + "<a href='/security'>Security</a>",
    "/security": "<h2>Compliance Certifications</h2><p>SOC 2 Type II, ISO 27001, GDPR</p>",
    **{f"/careers/job-{i}": "<p>A role description that is long enough to be kept by the cleaner here.</p>" for i in range(4)},
    **{f"/customers/story-{i}": "<p>A customer story that is long enough to be kept by the cleaner here.</p>" for i in range(4)},
}


FEED_SITE = {
    "/robots.txt": "User-agent: *\nAllow: /\n",
    "/feed": """<?xml version="1.0"?><rss><channel>
      <item><title>Healthtech Startup Medi Labs Raises $12M In Series A To Fund Expansion</title>
        <link>/news/medi</link><pubDate>Mon, 21 Dec 2026 09:00:00 +0000</pubDate>
        <description>The SaaS platform for clinics will hire engineers.</description></item>
      <item><title>Spendflo Raises $5M In Series A</title><link>/news/spendflo</link></item>
      <item><title>Tiny Co Bags ₹4 Cr In Seed Round</title><link>/news/tiny</link></item>
      <item><title>Three former Sequoia investors raise $335M fund</title><link>/news/fund</link></item>
      <item><title>Quiet Tools Raises $8M Series B</title><link>/news/quiet</link>
        <description>Workflow software for finance teams.</description></item>
      <item><title>Snackly Raises $10M Series A</title><link>/news/snack</link>
        <description>The D2C snack brand will open 40 stores.</description></item>
      <item><title>Old Co Raises $9M In Series A</title><link>/news/old</link>
        <pubDate>Wed, 09 Feb 2022 16:02:07 +0530</pubDate></item>
    </channel></rss>""",
    "/news/medi": "<p>Medi Labs, which sells software to clinics, raised a Series A led by Acme VC.</p>"
                  "<a href='https://medilabs.ai/'>Medi Labs</a><a href='https://acmevc.com/'>Acme VC</a>"
                  "<a href='https://linkedin.com/company/medi'>LinkedIn</a>",
    "/news/quiet": "<p>Quiet Tools raised a Series B round this week to grow its sales team in Europe.</p>",
}


class Fixture(BaseHTTPRequestHandler):
    SITE = SITE

    def do_GET(self):
        body = self.SITE.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write((body or "").encode())

    def log_message(self, *a):
        pass


def serve(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Tower(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["TOWER_OUTBOX"] = os.path.join(self.tmp.name, "outbox")
        self.store = SQLiteStore(os.path.join(self.tmp.name, "t.db"))
        seed.seed(self.store)
        self.server = serve(app.make_server(self.store, 0))
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()
        self.tmp.cleanup()

    def post(self, path, body, headers=None):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(),
                                     headers or {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.load(e)

    def sent(self):
        d = os.environ["TOWER_OUTBOX"]
        return len(os.listdir(d)) if os.path.isdir(d) else 0

    def get(self, path):
        req = urllib.request.Request(self.base + path)
        opener = urllib.request.build_opener(type("NoRedirect", (urllib.request.HTTPRedirectHandler,),
                                                  {"redirect_request": lambda *a, **k: None}))
        try:
            with opener.open(req) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def test_google_sign_in_gate(self):
        keys = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "ALLOWED_EMAILS", "AUTH")
        old = {k: os.environ.get(k) for k in keys}
        try:
            for k in keys:
                os.environ.pop(k, None)
            self.assertEqual(self.get("/api/live")[0], 200)          # not configured: open, as before
            os.environ.update(GOOGLE_CLIENT_ID="cid.apps.googleusercontent.com", GOOGLE_CLIENT_SECRET="x",
                              ALLOWED_EMAILS="owner@example.com")
            self.assertEqual(self.get("/api/live")[0], 401)
            code, headers, _ = self.get("/live")
            self.assertEqual((code, headers["Location"]), (302, "/login"))
            self.assertEqual(self.post("/api/decide", {"id": "x"})[0], 401)
            self.assertEqual(self.get("/healthz")[0], 200)
            code, headers, _ = self.get("/auth/start")                # state cookie + Google consent URL
            self.assertEqual(code, 302)
            self.assertIn("accounts.google.com", headers["Location"])
            self.assertIn("gmail.send", urllib.parse.unquote(headers["Location"]))
            self.assertIn("HttpOnly", headers["Set-Cookie"])
            code, headers, _ = self.get("/auth/callback?state=forged&code=c")   # state must match the cookie
            self.assertTrue(headers["Location"].startswith("/login?m="))
            sid = "s" * 40
            self.store.put("sessions", sid, {"id": sid, "email": "owner@example.com", "exp": 4e9})
            req = urllib.request.Request(self.base + "/api/live", headers={"Cookie": f"ct_session={sid}"})
            with urllib.request.urlopen(req) as r:
                self.assertEqual(json.load(r)["user"], "owner@example.com")
            self.store.put("sessions", sid, {"id": sid, "email": "someone@else.com", "exp": 4e9})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            cm.exception.close()
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def test_private_link(self):
        """Owner (23 Dec): open on another laptop with no password. Only the owner makes or stops the link."""
        def call(path, body=None, sid=None):
            req = urllib.request.Request(self.base + path, headers={"Content-Type": "application/json"},
                                         data=None if body is None else json.dumps(body).encode())
            if sid:
                req.add_header("Cookie", f"ct_session={sid}")
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, r.headers, r.read()
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read()
        env = {"GOOGLE_CLIENT_ID": "cid.apps.googleusercontent.com", "GOOGLE_CLIENT_SECRET": "x",
               "ALLOWED_EMAILS": "owner@example.com", "AUTH": "on"}
        with mock.patch.dict(os.environ, env):
            owner = "o" * 40
            self.store.put("sessions", owner, {"id": owner, "email": "owner@example.com", "exp": 4e9})
            self.assertEqual(call("/api/share", {})[0], 401)                       # strangers cannot make one
            for bad in ("", "guess", None):
                self.assertEqual(call("/api/open", {"key": bad})[0], 403)          # no link exists yet
            url = json.loads(call("/api/share", {}, owner)[2])["url"]
            key = url.split("/open#")[1]
            self.assertNotIn(key, json.dumps(self.store.all("meta")))              # only its hash is stored
            self.assertEqual(call("/open")[0], 200)
            self.assertEqual(call("/api/open", {"key": key + "x"})[0], 403)
            code, headers, _ = call("/api/open", {"key": key})
            self.assertEqual(code, 200)
            self.assertIn("HttpOnly", headers["Set-Cookie"])
            guest = headers["Set-Cookie"].split("ct_session=")[1].split(";")[0]
            live = json.loads(call("/api/live", sid=guest)[2])
            self.assertEqual((live["user"], live["owner"]), ("private link", False))
            self.assertEqual(call("/api/share", {}, guest)[0], 403)                # a visitor cannot manage it
            self.assertEqual(call("/api/share", {"off": True}, guest)[0], 403)
            json.loads(call("/api/share", {}, owner)[2])                           # a new link ends the old one
            self.assertEqual(call("/api/live", sid=guest)[0], 401)
            self.assertEqual(call("/api/open", {"key": key})[0], 403)
            key = json.loads(call("/api/share", {}, owner)[2])["url"].split("#")[1]
            guest = call("/api/open", {"key": key})[1]["Set-Cookie"].split("ct_session=")[1].split(";")[0]
            self.assertEqual(call("/api/live", sid=guest)[0], 200)
            self.assertEqual(call("/api/share", {"off": True}, owner)[0], 200)     # switched off: out at once
            self.assertEqual(call("/api/live", sid=guest)[0], 401)
            key = json.loads(call("/api/share", {}, owner)[2])["url"].split("#")[1]
            self.store.put("meta", "share", dict(self.store.get("meta", "share"), exp=1))
            self.assertEqual(call("/api/open", {"key": key})[0], 403)              # expired

    def test_evals_run_once_per_update(self):
        ran = []

        def fake(store):
            ran.append(1)
            store.put("meta", "evals", {"id": "evals", "commit": "abc", "at": "t",
                                        "results": [{"id": "A", "passed": True}, {"id": "B", "passed": False}]})
            app.EVALS["running"] = False
        with mock.patch.object(app, "run_evals", fake), mock.patch.dict(app.EVALS, {"running": False}):
            self.assertFalse(app.evals_after_update(self.store, "", wait=0))     # not on Render
            self.assertTrue(app.evals_after_update(self.store, "abc", wait=0))
            self.assertFalse(app.evals_after_update(self.store, "abc", wait=0))  # a wake-up: no second run
            self.assertEqual(len(ran), 1)
            self.assertEqual((app.EVALS["summary"]["passed"], app.EVALS["summary"]["failed"]), (1, ["B"]))

    def test_approved_email_becomes_agent_thread(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        self.post("/api/decide", {"id": "finedge.example", "action": "approve", "confirm": True})
        threads = self.store.all("threads")
        self.assertEqual(len(threads), 1)
        th = threads[0]
        self.assertEqual(th["to"], os.getenv("TEST_INBOX") or "test-inbox@example.com")
        self.assertEqual(th["messages"][0]["purpose"], "first email")
        code, r = self.post("/api/simulate-reply", {"thread": th["id"], "text": "Maybe next quarter."})
        self.assertEqual((code, r["reading"]["label"]), (200, "maybe"))
        live = json.loads(self.get("/api/live")[2])
        self.assertEqual(live["counters"]["replies"], 1)
        self.assertEqual(live["counters"]["needs_human"], 1)
        self.assertEqual(live["readings"][0]["second"], "maybe")      # second reader recorded
        self.assertEqual(live["disagreement"][-1]["pct"], 0)
        self.assertIn("deliberately", self.get("/live.js")[2].decode())
        self.post("/api/resolve", {"thread": th["id"]})
        self.assertFalse(self.store.get("threads", th["id"]).get("needs_human"))

    def test_runner_poll_reads_gmail_thread(self):
        from core import google, runner
        os.environ.pop("ANTHROPIC_API_KEY", None)
        self.post("/api/decide", {"id": "finedge.example", "action": "approve", "confirm": True})
        th = self.store.all("threads")[0]
        th["gmail_thread"] = "g1"
        th["seen"].append("m-me")                                        # the first email, as sent by the app
        self.store.put("threads", th["id"], th)
        sent, booked = [], []
        fake = {"ready": lambda scope="gmail.send": True, "grant": lambda: {"email": "me@gmail.com"},
                "thread_messages": lambda tid: [
                    {"id": "m-me", "from": "Me <me@gmail.com>", "message_id": "<a>", "at": 1, "body": "first"},
                    {"id": "m-in", "from": "Info <info@dayoneconsulting.in>", "message_id": "<b>", "at": 2,
                     "body": "Not a fit, please remove us."}],
                "send": lambda to, subj, body, tid=None, irt=None: sent.append((to, subj, tid, irt)) or
                {"id": "m-out", "thread": tid, "message_id": "<c>"}}
        saved = {k: getattr(google, k) for k in fake}
        try:
            for k, v in fake.items():
                setattr(google, k, v)
            self.assertEqual(runner.poll(self.store), 1)
            self.assertEqual(runner.poll(self.store), 0)                  # each message read once
            msgs = google.thread_messages("g1") + [
                {"id": "m-hand", "from": "Me <me@gmail.com>", "message_id": "<d>", "at": 4, "body": "typed by hand"}]
            google.thread_messages = lambda tid: msgs
            runner.poll(self.store)                                         # hand reply from own Gmail is read
            self.assertIn("typed by hand", [m["body"] for m in self.store.get("threads", th["id"])["messages"]])
        finally:
            for k, v in saved.items():
                setattr(google, k, v)
        th = self.store.get("threads", th["id"])
        self.assertEqual(th["state"]["reply_status"], "not_interested")
        self.assertEqual(len(sent), 1)
        to, subj, tid, irt = sent[0]
        self.assertEqual((tid, irt), ("g1", "<b>"))                       # answered in the same Gmail thread
        self.assertTrue(subj.startswith("Re: "))
        self.assertTrue(self.store.get("suppressed", "finedge.example"))
        self.assertEqual(self.store.all("crm")[0]["system"], "local")

    def test_eval_table_passes(self):
        """The Session 5 eval table (evals/cases.py) on fresh synthetic data: every case passes."""
        from evals import run as harness
        result = harness.run(seed=12345)
        failed = [(r["id"], r["observed"][:120]) for r in result["results"] if not r["passed"]]
        self.assertEqual(failed, [])
        self.assertGreaterEqual(len(result["results"]), 60)
        for r in result["results"]:
            self.assertTrue(r["input"] and r["expected"] and r["assertion"] and r["severity"] in ("Critical", "High", "Low"))

    def test_costs_per_call_and_per_run(self):
        from core import costs
        # Sonnet 5.5: $2 in / $10 out per million tokens; Haiku 5.5: $0.10 / $0.50
        self.assertEqual(costs.claude_usd("claude-sonnet-5-5", {"input_tokens": 1000, "output_tokens": 200}), 0.004)
        self.assertEqual(costs.claude_usd("claude-haiku-5-5", {"input_tokens": 1000, "output_tokens": 200}), 0.0002)
        self.assertIsNone(costs.claude_usd("unknown-model", {"input_tokens": 1}))
        old = costs.STORE
        costs.STORE = self.store
        try:
            body = {"model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "{}"}],
                    "usage": {"input_tokens": 1000, "output_tokens": 200}}

            class Res(io.BytesIO):
                def __enter__(self): return self
                def __exit__(self, *a): self.close()
            with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test"}), \
                    mock.patch("urllib.request.urlopen", lambda req, timeout=0: Res(json.dumps(body).encode())):
                costs.set_run("discovery-x", "Discovery run X")
                costs.claude({"model": "claude-sonnet-5-5"}, "draft email", note="Acme")
                costs.hunter("acme.com")
                costs.clear_run()
                costs.claude({"model": "claude-sonnet-5-5"}, "read reply (agent)")
            sm = costs.summary(self.store.all("costs"))
            self.assertEqual(sm["total_calls"], 3)
            self.assertEqual(sm["total_usd"], 0.008)
            run = next(r for r in sm["runs"] if r["run"] == "discovery-x")
            self.assertEqual((run["calls"], run["usd"], run["by_kind"]["hunter lookup"]["calls"]), (2, 0.004, 1))
            self.assertTrue(any(r["run"] == "agent" for r in sm["runs"]))
            self.assertEqual(sm["avg_claude_usd"], 0.004)
        finally:
            costs.STORE = old

    def test_learning_graph_per_draft(self):
        scores = [80, 60, 100, 40, 50, 20, 0, 10, 0, 0]
        reviews = [{"id": str(i), "lead_id": f"l{i}", "company": f"C{i}", "at": f"2026-12-{10 + i}T10:00:00+00:00",
                    "decision": "rejected" if v == 100 else "approved" if v == 0 else "edited", "score": v}
                   for i, v in enumerate(scores)]
        drafts = [{"id": f"l{i}", "lead_id": f"l{i}", "model": "template" if i < 3 else "claude-sonnet-5-5",
                   "retrieved": {"results": [{}] * min(i, 3)}} for i in range(10)]
        g = metrics.learning_graph(reviews, drafts)
        self.assertEqual([p["score"] for p in g["points"]], scores)           # one point per draft, in order
        self.assertEqual([p["learned_from"] for p in g["points"]][:4], [0, 0, 0, 3])  # templates do not learn
        self.assertEqual(g["points"][4]["rolling"], 66.0)                      # average of the last 5
        self.assertEqual(g["trend"], {"first": 66.0, "last": 6.0, "change": -60.0})
        self.assertIsNone(metrics.learning_graph(reviews[:9], drafts)["trend"])  # under 2 x MIN_N: no claim
        live = app.runner.live(self.store)
        self.assertIn("points", live["learning"])

    def test_evals_page_and_api(self):
        code, _, page = self.get("/evals")
        self.assertEqual(code, 200)
        self.assertIn(b"/evals.js", page)
        code, _, r = self.get("/api/evals")
        self.assertEqual(code, 200)
        self.assertIn("running", json.loads(r))

    def test_contact_without_email_needs_public_source(self):
        lead = self.store.get("leads", "shiptrack.example")
        lead["contact"] = None
        self.store.put("leads", lead["id"], lead)
        code, r = self.post("/api/contact", {"id": lead["id"], "name": "Ana Ruiz", "title": "Co-Founder"})
        self.assertEqual(code, 400)
        code, r = self.post("/api/contact", {"id": lead["id"], "name": "Ana Ruiz", "title": "Co-Founder",
                                             "source": "https://shiptrack.example/about"})
        self.assertEqual(code, 200, r)
        c = self.store.get("leads", lead["id"])["contact"]
        self.assertEqual((c["email"], c["url"]), (None, "https://shiptrack.example/about"))

    def test_neon_store_round_trip(self):
        from core import store as st
        rows = {}
        def fake_sql(self, q, p=()):
            if q.startswith("insert"):
                rows[(p[0], p[1])] = p[2]
            elif q.startswith("select"):
                return [{"id": i, "data": d} for (c, i), d in rows.items() if c == p[0]]
            elif q.startswith("delete"):
                rows.pop((p[0], p[1]), None)
            return []
        old = st.NeonStore._sql
        st.NeonStore._sql = fake_sql
        try:
            os.environ["DATABASE_URL"] = "postgresql://u:p@ep-x.neon.tech/db?sslmode=require"
            n = st.open_store()
            self.assertIsInstance(n, st.NeonStore)
            n.put("leads", "a", {"x": 1})
            got = n.get("leads", "a"); got["x"] = 2                        # callers get copies
            self.assertEqual(n.get("leads", "a"), {"x": 1})
            self.assertEqual(st.NeonStore("postgresql://u:p@ep-x.neon.tech/db").all("leads"), [{"x": 1}])
            n.delete("leads", "a")
            self.assertEqual((n.all("leads"), rows), ([], {}))
            u = "postgresql://u:p@ep-x.neon.tech/db"
            for pasted in (f" {u} ", f"'{u}'", f"psql '{u}'", f'"{u}"'):
                self.assertEqual(st.database_url(pasted), (u, None))
            self.assertIsNone(st.database_url("ep-x.neon.tech")[0])
            self.assertIn("postgresql://", st.database_url("ep-x.neon.tech")[1])
            self.assertIsNone(st.url_from_parts({"PGHOST": "ep-x.neon.tech"}))
            self.assertEqual(st.url_from_parts({"PGHOST": " ep-x.neon.tech ", "PGPASSWORD": "npg_a/b "}),
                             "postgresql://neondb_owner:npg_a%2Fb@ep-x.neon.tech/neondb?sslmode=require")
        finally:
            st.NeonStore._sql = old
            os.environ.pop("DATABASE_URL", None)

    def test_live_scraper_loop(self):
        site = serve(ThreadingHTTPServer(("127.0.0.1", 0), Fixture))
        scraper.ALLOW_PRIVATE, scraper.DELAY = True, 0
        try:
            lead = scoring.research("127.0.0.1", base=f"http://127.0.0.1:{site.server_port}/")
        finally:
            scraper.ALLOW_PRIVATE = False
            site.shutdown()
            site.server_close()
        self.assertEqual(lead["score"], 100)
        self.assertEqual(lead["band"], "qualify")
        self.assertEqual(lead["contact"]["email"], "priya@127.0.0.1")
        self.assertIsNone(lead["certified"])  # text inside <script> is ignored
        self.assertLessEqual(lead["telemetry"]["extra_fetches"], 4)
        self.assertFalse(any(u.endswith("/team") for u in lead["telemetry"]["pages"]))

    def test_crawler_reads_security_page_and_one_page_per_section(self):
        busy = type("Busy", (Fixture,), {"SITE": BUSY_SITE})
        site = serve(ThreadingHTTPServer(("127.0.0.1", 0), busy))
        scraper.ALLOW_PRIVATE, scraper.DELAY = True, 0
        try:
            lead = scoring.research("127.0.0.1", base=f"http://127.0.0.1:{site.server_port}/")
        finally:
            scraper.ALLOW_PRIVATE = False
            site.shutdown()
            site.server_close()
        pages = lead["telemetry"]["pages"]
        self.assertTrue(any(u.endswith("/security") for u in pages))
        self.assertLessEqual(sum("/careers/" in u for u in pages), 1)
        self.assertLessEqual(sum("/customers/" in u for u in pages), 1)
        self.assertTrue(lead["certified"])  # heading "Compliance Certifications" + the names below it
        self.assertEqual(lead["band"], "drop")

    def test_real_site_false_positives(self):
        page = lambda t: {"u": {"text": t, "footer": "", "links": []}}
        sig = lambda t: scoring.extract(page(t))["signals"]
        # employee benefits and product examples are not security-sensitive buyers
        self.assertIsNone(sig("Medical insurance for you and your family.")["sensitive_buyers"])
        self.assertIsNone(sig("Stop vendor creation and payment approval sitting with one user.")["sensitive_buyers"])
        self.assertTrue(sig("Trusted by banks and credit unions across Asia.")["sensitive_buyers"])
        # the word SaaS is not a cloud-native stack; procurement as a department is not buyer pressure
        self.assertIsNone(sig("Discovered us through a SaaS website.")["cloud_native"])
        self.assertIsNone(sig("Share reports with finance, procurement, and leadership.")["enterprise_pressure"])
        self.assertIsNone(sig("Configure SSO and workspace security from one screen.")["enterprise_pressure"])
        self.assertTrue(sig("Every enterprise customer sends a security questionnaire.")["enterprise_pressure"])
        self.assertIsNone(sig("Think of us as 'AWS for financial services'.")["cloud_native"])
        self.assertTrue(sig("Think of us as a bank API.\nWe run on AWS in Mumbai.")["cloud_native"])
        self.assertIsNone(sig("Integrated APIs with top insurers and HR tools.")["sensitive_buyers"])
        self.assertIsNone(sig("Get better rates with lower fees than traditional banks.")["sensitive_buyers"])
        self.assertIsNone(sig("Software Engineer, Infrastructure, Public Sector")["sensitive_buyers"])
        # a long keyword-stuffed line: the quote still shows the word that earned the points
        long = "Collections platform | " * 20 + "built for banks and NBFCs | " + "Debt recovery | " * 10
        self.assertIn("banks", sig(long)["sensitive_buyers"]["quote"])

    def test_certification_wording_seen_on_real_sites(self):
        page = lambda t: {"u": {"text": t, "footer": "", "links": []}}
        claim = lambda t, c=None: scoring.certification(page(t), c)
        self.assertTrue(claim("Acme complies with GDPR, NIST, SOC 2 Type II and ISO/IEC 27001.", "acme")[0])
        self.assertTrue(claim("Certified across four compliance standards\nSOC 2, ISO 27001, GDPR, and HIPAA.")[0])
        self.assertTrue(claim("We're SOC 2 certified so your team can trust us.")[0])
        self.assertTrue(claim("ISO/IEC 27001:2013, SOC 2 Type 2, and GDPR certified")[0])  # list, then claim
        self.assertIsNone(claim("Our software helps you get SOC 2 and ISO 27001 certified fast.")[0])
        self.assertIsNone(claim("Ensure your team complies with SOC 2 controls.")[0])
        found, badge = claim("Contract software for legal teams everywhere.\nSOC 2 Type II\nISO 27001")
        self.assertIsNone(found)  # a bare badge is not proof either way: flagged for a human
        self.assertEqual(badge["quote"], "SOC 2 Type II")
        self.assertIsNone(scoring.extract(page("Built for legal.\nSOC 2 Type II"))["signals"]["cert_gap"])
        linked = lambda href: scoring.certification({"https://acme.com/": {"text": "Hello.", "footer": "", "links": [href]}})[1]
        self.assertTrue(linked("https://trust.acme.com/"))  # a trust centre withholds the gap points too
        self.assertTrue(linked("https://acme.trust.site/"))
        self.assertIsNone(linked("https://www.trustpilot.com/review/acme.com"))

    def test_contacts_and_headcount_seen_on_real_sites(self):
        text, _, _ = scraper.clean("<div>Asha Menon</div><div>CTO and Co-Founder</div>"
                                   "<div>Our Team</div><div>Co-Founder &amp; CEO</div>"
                                   "<p>Ravi Kumar, Co-Founder &amp; CTO, Othercorp</p>")
        found = scoring.find_contacts({"u": {"text": text}}, "acme")
        self.assertEqual([(c["name"], c["rank"]) for c in found], [("Asha Menon", 3)])  # no testimonial, no "Our Team"
        both = scoring.find_contacts({"u": {"text": "Siva Raman\nCo-Founder & CTO"}})
        self.assertEqual(both[0]["rank"], 3)  # ranked as CTO, its best title
        names = lambda t: [c["name"] for c in scoring.find_contacts({"u": {"text": t}}, "acme")]
        # a customer testimonial: quote, then name and title
        self.assertEqual(names('"Signatures now take minutes, not days."\nFelix Moreno\nCo Founder'), [])
        # markup glued the name to the title; an advisor from another company is still rejected
        self.assertEqual(names("Rohan TandonCo-Founder & CEO\nGaurav ShahFounder, Othercorp"), ["Rohan Tandon"])
        # "of Othercorp" is the company, not part of the title
        self.assertEqual(names("Ep 7 | Mira Joshi, Co-Founder & CEO of Othercorp"), [])
        self.assertEqual(names("Ep 7 | Mira Joshi, Co-Founder & CEO of Acme"), ["Mira Joshi"])
        cpto = scoring.find_contacts({"u": {"text": "Anil Rao\nCo-Founder & CPTO"}})
        self.assertEqual(cpto[0]["rank"], 3)  # Chief Product & Technology Officer sits with the CTO
        hc = lambda t: scoring.headcount_of({"u": {"text": t}}, "acme")
        self.assertIsNone(hc("Today Deel has 1,000+ employees using the product."))
        self.assertIsNone(hc("Whether you're moving 100 people or 100,000+, we help."))
        self.assertEqual(hc("We are a team of 1,200 people."), 1200)
        _, footer, _ = scraper.clean("<footer><style>.a{color:red}</style>SOC 2 Type II certified</footer>")
        self.assertEqual(footer, "SOC 2 Type II certified")

    def test_funding_headlines(self):
        ev = discovery.funding_event
        e = ev("Lymph Labs Raises ₹38 Cr From upGrad To Build AI Platform For Doctors")
        self.assertEqual((e["company"], e["amount"]), ("Lymph Labs", "₹38 Cr"))
        e = ev("Healthtech Startup Medi Labs Raises $12M In Series A To Fund Expansion")
        self.assertEqual((e["company"], e["stage"]), ("Medi Labs", "Series A"))  # "to fund" is not a VC fund
        self.assertEqual(ev("Tiny Co Bags ₹4 Cr In Seed Round")["stage"], "Seed")
        self.assertIsNone(ev("Three former Sequoia investors raise $335M to make 20 bets"))
        self.assertIsNone(ev("Blume-Backed Flash AI To Shut Down After Failing To Raise Fresh Capital"))
        self.assertIsNone(ev("Purplle's FY26 Loss Widens 40% To ₹97 Cr"))
        self.assertEqual(ev("Blume-Backed Zeta Raises $3M")["company"], "Zeta")
        # investment firms raising funds, as seen in the live feeds
        self.assertIsNone(ev("T. Rowe Price raises $880M for late-stage startups"))
        self.assertIsNone(ev("Africa’s LoftyInc Capital closes $60M fund to back early-stage startups"))
        # names as the live headlines write them
        for title, name in (("DeepSeek reportedly raises $15B days after US restrictions", "DeepSeek"),
                            ("Viral AI startup Instinct has raised $350M at a $2.5B valuation", "Instinct"),
                            ("Y Combinator-Backed Fintech Karbon Card Raises $15 Mn", "Karbon Card"),
                            ("Pet care brand Nootie raises Rs 11.3 Cr led by Kairon Capital", "Nootie"),
                            ("[Update] Exclusive: Increff Bags $12 Mn Led By Premji Invest", "Increff"),
                            ("AI Labs Raises $3M", "AI Labs")):
            self.assertEqual(ev(title)["company"], name, title)
        self.assertEqual(ev("Dynolt raises $5M in pre-Series A led by Transition VC")["stage"], "Seed")
        self.assertEqual(ev("Oben Raises INR 40 Cr In Series A", "It raised a seed round in 2023.")["stage"], "Series A")
        self.assertEqual(ev("Oben Raises INR 40 Cr", "The Series A follows its pre-Series A in 2024.")["stage"], "Series A")
        self.assertEqual([ev(t)["usd_m"] for t in ("Acme raises $15B", "Acme raises Rs 65 Cr", "Acme raises $17 million")],
                         [15000, 7.8, 17])
        links = ["https://inc42.com/x", "https://upgrad.com/", "https://www.lymphlabs.ai/about"]
        self.assertEqual(discovery.company_domain("Lymph Labs", links, "inc42.com"), "lymphlabs.ai")
        self.assertIsNone(discovery.company_domain("Lymph Labs", links[:2], "inc42.com"))  # never guessed

    def test_domain_probe_needs_name_and_news_overlap(self):
        homes = {"absolute.com": "Absolute Software secures endpoints for IT teams and keeps laptops compliant.",
                 "meridian.ai": "Meridian is the agentic spreadsheet for finance teams that model every day.",
                 "sugar.fit": "Sugar.fit helps people reverse diabetes with coaching and continuous monitoring."}

        class FakeSite:
            def __init__(self, domain, base=None):
                self.base = base or domain

            def load_robots(self):
                pass

            def read(self, base):
                if base not in homes:
                    raise scraper.ScrapeError("robots_unreadable:dns_failed")
                return {"text": homes[base], "footer": "", "links": []}

        real, discovery.Site = discovery.Site, FakeSite
        try:
            probe = discovery.probe_domain
            # same name, different business: rejected
            self.assertIsNone(probe("Absolute", "Agritech Startup Absolute Raises $100 Mn To Help Farmers Grow Crops")[0])
            self.assertEqual(probe("Meridian", "Meridian raises $17 million to remake the agentic spreadsheet")[0], "meridian.ai")
            self.assertEqual(probe("Sugar.fit", "Sugar.fit raises $17M", "diabetes reversal startup")[0], "sugar.fit")
            self.assertIsNone(probe("Nowhere Co", "Nowhere Co raises $5M for spreadsheets")[0])
        finally:
            discovery.Site = real
        self.assertIsNone(discovery.funding_event("How 2 UC Berkeley dropouts raised $28M for robots"))
        self.assertEqual(discovery.funding_event("Hyderabad-based Trefoil Packaging raises Rs 300 Cr")["company"], "Trefoil Packaging")

    def test_public_customers_excluded_by_name(self):
        path = os.path.join(self.tmp.name, "c.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write("# comment\nSpendflo\nScribble Data\nRocketlane | rocketlane.com\n")
        self.assertEqual(drafting.load_public_customers(self.store, path), 3)
        self.assertEqual(drafting.load_public_customers(self.store, path), 0)  # idempotent
        for domain, name in (("spendflo.com", None), ("scribbledata.io", None), ("app.rocketlane.com", None),
                             (None, "Scribble Data Inc")):
            self.assertTrue(drafting.is_excluded(self.store, domain, name), (domain, name))
        self.assertIsNone(drafting.is_excluded(self.store, "quiettools.com", "Quiet Tools"))
        lead = dict(self.store.get("leads", "finedge.example"), company="Spendflo")
        self.assertTrue(any("EXCLUDED" in v for v in drafting.check_rules(self.store, lead, "Hi", "Hello")))

    def test_discovery_from_a_feed(self):
        drafting.load_public_customers(self.store, os.path.join(os.path.dirname(app.__file__), "data", "public_customers.txt"))
        news = serve(ThreadingHTTPServer(("127.0.0.1", 0), type("News", (Fixture,), {"SITE": FEED_SITE})))
        scraper.ALLOW_PRIVATE, scraper.DELAY = True, 0
        try:
            found = discovery.discover(self.store, [f"http://127.0.0.1:{news.server_port}/feed"], max_probes=0,
                                       log=lambda *a: None)  # no probing: it would reach the internet
        finally:
            scraper.ALLOW_PRIVATE = False
            news.shutdown()
            news.server_close()
        got = {r["company"]: (r["status"], r["domain"]) for r in found}
        self.assertEqual(got, {"Medi Labs": ("shortlisted", "medilabs.ai"), "Spendflo": ("rejected", None),
                               "Tiny Co": ("rejected", None), "Quiet Tools": ("needs_website", None),
                               "Old Co": ("rejected", None), "Snackly": ("rejected", None)})
        why = {r["company"]: r["note"] for r in found}
        self.assertIn("customer", why["Spendflo"])
        self.assertIn("Seed", why["Tiny Co"])
        self.assertIn("18 months", why["Old Co"])  # Feb 2022
        self.assertIn("Not B2B software", why["Snackly"])
        self.assertEqual([r["company"] for r in discovery.shortlist(self.store)], ["Medi Labs"])
        medi = self.store.get("discovered", "medi")
        lead = {"breakdown": scoring.score({})[1], "band": "drop", "stage": None, "certified": None,
                "b2b_saas": {"quote": "x", "url": "u"}, "contact": None}
        discovery.apply_news(lead, medi)
        self.assertEqual((lead["stage"], lead["score"]), ("Series A", 15))  # growth quoted from the headline
        self.assertEqual([r["evidence"]["url"] for r in lead["breakdown"] if r["key"] == "growth"], [medi["url"]])

    def test_rubric1_reasons(self):
        ev = lambda title, desc="": dict(discovery.funding_event(title, desc), headline=title, description=desc)
        passes = lambda e, age=10: discovery.rubric1(e, age, None)
        self.assertTrue(passes(ev("Karta raises $50M Series B to help rich foreigners use American credit", "fintech"))[0])
        self.assertTrue(passes(ev("Savitar raises $45M for its AI operating system for energy utilities"))[0])
        self.assertIn("round not named", passes(ev("Savitar raises $45M for its AI operating system"))[1])
        self.assertFalse(passes(ev("Kara raises $8.2M to cool AI chips with lab-grown diamonds"))[0])
        self.assertFalse(passes(ev("Cleaning robot maker LionsBot raises $84.4M"))[0])
        self.assertFalse(passes(ev("Acme raises $40M Series A", "enterprise software"), age=600)[0])
        self.assertIn("later than Series C", passes(ev("Acme raises $90M Series D", "SaaS"))[1])
        self.assertIn("likely seed", passes(ev("Acme raises $1.5M", "SaaS"))[1])
        self.assertIn("customer", discovery.rubric1(ev("Acme raises $9M Series A", "SaaS"), 1, {"name": "Acme"})[1])

    def test_job_board_evidence(self):
        links = ["/careers", "https://boards.greenhouse.io/acmehq/jobs/123", "https://jobs.lever.co/other"]
        self.assertEqual(jobs.board_of(links, "https://acme.com/")[0],
                         "https://boards-api.greenhouse.io/v1/boards/acmehq/jobs?content=true")
        self.assertEqual(jobs.board_of(["https://jobs.lever.co/acme/abc"])[0], "https://api.lever.co/v0/postings/acme?mode=json")
        self.assertIsNone(jobs.board_of(["https://acme.com/careers"]))
        gh = {"jobs": [{"title": "GRC Manager", "absolute_url": "https://boards.greenhouse.io/acmehq/jobs/1",
                        "content": "&lt;p&gt;Own our first SOC 2 audit and answer security questionnaires from enterprise customers.&lt;/p&gt;"},
                       {"title": "Enterprise Account Executive", "absolute_url": "https://boards.greenhouse.io/acmehq/jobs/2", "content": ""}]
               + [{"title": f"Engineer {i}", "absolute_url": f"u{i}", "content": ""} for i in range(4)]}
        roles = jobs.parse(gh)
        self.assertEqual(len(roles), 6)
        sig = jobs.signals(roles, "https://boards.greenhouse.io/acmehq")
        self.assertEqual(sig["compliance_intent"]["quote"], "Open role: GRC Manager")
        self.assertIn("Enterprise Account Executive", sig["enterprise_pressure"]["quote"])
        self.assertIn("6 open roles", sig["growth"]["quote"])
        # the job text runs through the same Rubric 2 patterns
        facts = scoring.extract(jobs.as_pages(roles))
        self.assertIn("security questionnaires", facts["signals"]["enterprise_pressure"]["quote"])
        lever = jobs.parse([{"text": "Security Engineer", "hostedUrl": "https://jobs.lever.co/acme/x",
                             "descriptionPlain": "We are SOC 2 Type II certified and growing."}])
        self.assertTrue(scoring.certification(jobs.as_pages(lever))[0])  # a claim in a job post still drops them
        self.assertEqual(jobs.signals(lever, "b")["compliance_intent"]["quote"], "Open role: Security Engineer")

    def test_live_run_fixes_crux_and_savitar(self):
        team = {"https://crux.com/about": {"text": "Emily Verlinde\nChief Compliance Officer\nJames Wright\nHead of Commercial\n"
                                                    "Alfred Johnson\nCo-founder & CEO", "footer": "", "links": []}}
        # someone already employed is not compliance intent...
        self.assertIsNone(scoring.extract(team)["signals"]["compliance_intent"])
        # ...but the same title on a careers page is an open role
        self.assertTrue(scoring.extract({"https://x.com/careers": team["https://crux.com/about"]})["signals"]["compliance_intent"])
        # Rubric 3: the Chief Compliance Officer comes before the CEO
        self.assertEqual(scoring.pick_contact(scoring.find_contacts(team, "crux"), None)[0]["name"], "Emily Verlinde")
        self.assertEqual(drafting.name_key("Savitar Enterprises"), drafting.name_key("Savitar"))  # one story, two feeds

    def test_research_reads_the_linked_job_board(self):
        real = jobs.read_board
        calls = []
        jobs.read_board = lambda url: calls.append(url) or [
            {"title": "Compliance Analyst", "url": "https://jobs.lever.co/busy/1", "text": "Help us prepare for SOC 2."}]
        site = {"/robots.txt": "User-agent: *\nAllow: /\n",
                "/": "<p>Workflow software platform for finance teams at growing companies everywhere.</p>"
                     "<a href='https://jobs.lever.co/busy'>All open roles</a>"}
        srv = serve(ThreadingHTTPServer(("127.0.0.1", 0), type("Busy", (Fixture,), {"SITE": site})))
        scraper.ALLOW_PRIVATE, scraper.DELAY = True, 0
        try:
            lead = scoring.research("127.0.0.1", f"http://127.0.0.1:{srv.server_port}/", known={"growth"})
        finally:
            scraper.ALLOW_PRIVATE = False
            jobs.read_board = real
            srv.shutdown()
            srv.server_close()
        self.assertEqual(calls, ["https://api.lever.co/v0/postings/busy?mode=json"])
        self.assertLessEqual(lead["telemetry"]["extra_fetches"], scraper.MAX_EXTRA)  # the board counts against the cap
        intent = next(r for r in lead["breakdown"] if r["key"] == "compliance_intent")
        self.assertEqual(intent["points"], 25)
        self.assertEqual(lead["jobs"]["roles"], 1)

    def test_private_addresses_and_linkedin_refused(self):
        for url in ("http://127.0.0.1/", "http://169.254.169.254/", "https://www.linkedin.com/"):
            with self.assertRaises(scraper.ScrapeError):
                scraper.fetch(url)

    def test_certification_claim_versus_mention(self):
        page = lambda t: {"u": {"text": t, "footer": "", "links": []}}
        self.assertTrue(scoring.certification(page("Acme is SOC 2 Type II certified."))[0])
        self.assertIsNone(scoring.certification(page("We are preparing for our SOC 2 audit."))[0])

    def test_approval_needs_confirmation_and_sends_once(self):
        d = {"id": "finedge.example", "action": "approve"}
        self.assertEqual(self.post("/api/decide", d)[0], 400)
        self.assertEqual(self.sent(), 0)
        self.assertEqual(self.post("/api/decide", dict(d, confirm=True))[0], 200)
        self.assertEqual(self.post("/api/decide", dict(d, confirm=True))[0], 409)
        self.assertEqual(self.sent(), 1)

    def test_edit_stores_one_three_part_record(self):
        draft = self.store.get("drafts", "finedge.example")
        body = draft["body"].replace("Would a 15-minute look be useful?", "Worth a look before the auditor call?")
        base = {"id": draft["id"], "action": "edit", "body": body, "confirm": True}
        self.assertEqual(self.post("/api/decide", base)[0], 400)  # no why
        before = len(self.store.all("corrections"))
        self.assertEqual(self.post("/api/decide", dict(base, why="sharper CTA", tags=["cta"]))[0], 200)
        record = [c for c in self.store.all("corrections") if c["why"] == "sharper CTA"][0]
        self.assertTrue(record["draft"] and record["final"] and record["situation"]["stage"] == "Series B")
        self.assertEqual(len(self.store.all("corrections")), before + 1)

    def test_excluded_and_invented_claims_blocked(self):
        self.post("/api/exclude", {"domain": "www.finedge.example"})
        r = self.post("/api/decide", {"id": "finedge.example", "action": "approve", "confirm": True})
        self.assertEqual(r[0], 422)
        lead = self.store.get("leads", "ledgerloop.example")
        self.assertTrue(drafting.check_rules(self.store, lead, "Hi", "We cut audit time by 70%. [Name]"))
        self.assertEqual(self.sent(), 0)

    def test_cross_site_post_refused(self):
        r = self.post("/api/exclude", {"domain": "x.com"}, {"Content-Type": "text/plain"})
        self.assertEqual(r[0], 403)
        r = self.post("/api/exclude", {"domain": "x.com"},
                      {"Content-Type": "application/json", "Origin": "https://evil.example"})
        self.assertEqual(r[0], 403)

    def test_clearing_demo_data_and_title_matching(self):
        self.post("/api/decide", {"id": "finedge.example", "action": "approve", "confirm": True})
        self.store.put("reviews", "live", {"id": "live", "lead_id": "real.com", "decision": "approved",
                       "score": 0, "segment": "x", "role": "y", "at": "2026-01-01T00:00:00+00:00"})
        self.post("/api/clear-demo", {})
        self.assertEqual([r["id"] for r in self.store.all("reviews")], ["live"])
        self.assertEqual(self.store.all("leads"), [])
        self.assertEqual(scoring.find_contacts({"u": {"text": "Jane Doe, Director of Marketing"}}), [])

    def test_retrieval_floor(self):
        self.assertEqual(drafting.retrieve(self.store, "audit-prep hiring", floor=0.99)["results"], [])
        self.assertTrue(drafting.retrieve(self.store, "audit-prep hiring signal", segment="Fintech",
                                          stage="Series B")["results"])

    def test_store_closes_and_env_file_with_bom(self):
        # Windows: an open SQLite file cannot be deleted; Notepad may write a BOM into .env
        path = os.path.join(self.tmp.name, "x.db")
        s = SQLiteStore(path)
        s.put("meta", "k", {"v": 1})
        s.close()
        os.remove(path)
        env = os.path.join(self.tmp.name, ".env")
        with open(env, "w", encoding="utf-8-sig") as f:
            f.write("TOWER_BOM_CHECK=yes\n")
        os.environ.pop("TOWER_BOM_CHECK", None)
        app.load_env(app.pathlib.Path(env))
        self.assertEqual(os.environ.pop("TOWER_BOM_CHECK", None), "yes")

    def test_high_severity_found_automatically(self):
        lead = {"id": "acme.example", "domain": "acme.example", "company": "Acme", "stage": "Series B",
                "contact": {"name": "Jane Doe", "title": "CTO"}}
        clean = drafting.severity(lead, "Compliance at Acme", "Hi Jane,\n\nAcme's Series B news caught my eye.")
        self.assertEqual(clean, [])
        bad = drafting.severity(lead, "Compliance", "Hi John,\n\nCongrats on the Series C, Globex team.", ["Globex"])
        self.assertEqual(len(bad), 4)  # company never named, other company, wrong stage, wrong first name
        # the decision records it as high severity without the reviewer ticking the box
        draft = self.store.get("drafts", "finedge.example")
        lead = self.store.get("leads", "finedge.example")
        self.store.put("drafts", draft["id"], dict(draft, body=draft["body"] + "\nCongrats on the Series D."))
        r = self.post("/api/decide", {"id": draft["id"], "action": "reject", "why": "wrong stage"})
        self.assertEqual(r[0], 200)
        review = [x for x in self.store.all("reviews") if x["lead_id"] == lead["id"]][0]
        self.assertTrue(review["severe"] and review["severe_auto"])

    def test_review_mode_shape_and_sampling(self):
        self.assertEqual(metrics.review_mode([], "Fintech", "CTO", "x")["mode"], "full")
        weeks = ["2026-11-30", "2026-12-07"]
        rows = [{"decision": "approved", "score": 0, "segment": "S", "role": "CTO", "at": f"{w}T10:00:00+00:00"}
                for w in weeks for _ in range(5)]
        ids = [f"lead{i}.example" for i in range(200)]
        modes = [metrics.review_mode(rows, "S", "CTO", i)["mode"] for i in ids]
        self.assertEqual(metrics.review_mode(rows, "S", "CTO", ids[0])["state"], "Strategic Automation")
        self.assertTrue(20 <= modes.count("full") <= 60)  # about 20% sampled, forever
        self.assertEqual(modes, [metrics.review_mode(rows, "S", "CTO", i)["mode"] for i in ids])  # stable
        tripped = rows + [dict(rows[0], severe=True, at="2026-12-08T10:00:00+00:00")]
        self.assertEqual(metrics.review_mode(tripped, "S", "CTO", ids[1]),
                         {"state": "Dynamic Tripwire", "mode": "full",
                          "why": "Dynamic Tripwire: every draft gets a full review."})

    def test_weekday_schedule(self):
        dt = app.datetime.datetime
        self.assertEqual(app.next_run(dt(2026, 12, 21, 7, 0)), dt(2026, 12, 21, 8, 0))   # Monday, before 8
        self.assertEqual(app.next_run(dt(2026, 12, 21, 8, 0)), dt(2026, 12, 22, 8, 0))   # at 8: next day
        self.assertEqual(app.next_run(dt(2026, 12, 25, 9, 0)), dt(2026, 12, 28, 8, 0))   # Friday -> Monday

    def test_hunter_only_with_key_and_on_ladder(self):
        from core import hunter
        lead = {"domain": "acme.example", "band": "review", "contact": None, "flags": ["No decision-maker found"]}
        data = {"data": {"emails": [
            {"value": "pat@acme.example", "first_name": "Pat", "last_name": "Lee", "position": "Sales Manager", "confidence": 99},
            {"value": "sam@acme.example", "first_name": "Sam", "last_name": "Roy", "position": "CTO", "confidence": 90},
            {"value": "kim@acme.example", "first_name": "Kim", "last_name": "Ng", "position": "Head of Security", "confidence": 40}]}}
        os.environ.pop("HUNTER_API_KEY", None)
        self.assertIn("skipped", hunter.enrich(dict(lead), scoring.LADDER, get=lambda u: data))
        os.environ["HUNTER_API_KEY"] = "test"
        try:
            self.assertIn("skipped", hunter.enrich(dict(lead, band="drop"), scoring.LADDER, get=lambda u: data))
            hunter.enrich(lead, scoring.LADDER, get=lambda u: data)
            # Sales Manager is off the ladder; Head of Security is below the confidence floor
            self.assertEqual((lead["contact"]["email"], lead["contact"]["email_source"]), ("sam@acme.example", "hunter.io"))
            self.assertFalse(any(f.startswith("No decision") for f in lead["flags"]))
        finally:
            os.environ.pop("HUNTER_API_KEY", None)

    def _agent_world(self, slots=None, fail=None):
        from core import agent
        calls = {"sent": [], "booked": [], "crm": [], "suppressed": [], "cal": 0}
        def err(name):
            kind = (fail or {}).get(name)
            if kind:
                raise agent.ToolError(f"{name} {kind}", permanent=(kind == "permanent"))
        def send_email(th, body):
            err("send_email"); calls["sent"].append(body); return "m1"
        def check_calendar(after, n):
            calls["cal"] += 1; err("check_calendar")
            return slots or [f"2026-12-{d}T{h}:00:00+05:30" for d in (24, 26, 29, 30) for h in (11, 15, 17)]
        def is_free(iso):
            err("check_calendar"); return iso != "2026-12-24T09:00:00+05:30"
        def book_meeting(th, iso):
            err("book_meeting"); calls["booked"].append(iso); return {"id": "e1"}
        def update_crm(th):
            err("update_crm"); calls["crm"].append(th["company"]); return "c1"
        tools = {"send_email": send_email, "check_calendar": check_calendar, "is_free": is_free,
                 "book_meeting": book_meeting, "update_crm": update_crm,
                 "suppress": lambda a: calls["suppressed"].append(a)}
        th = agent.new_thread({"id": "L1", "company": "Northwind Pay", "contact": {"name": "Priya Nair"}},
                              {}, "info@dayoneconsulting.in")
        return agent, th, tools, calls

    def test_reply_meaning_table_session5(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        agent, th, tools, calls = self._agent_world()
        self.assertEqual(agent.handle_reply(th, "Sounds great, let's talk.", tools)["label"], "interested")
        self.assertEqual(th["state"]["meeting_status"], "pending_confirmation")
        self.assertEqual(len(th["state"]["times_proposed"]), 3)
        self.assertIn("Northwind Pay", calls["sent"][-1])               # company name kept in the body
        # Critical: not interested -> suppressed, no further outreach
        agent2, th2, tools2, calls2 = self._agent_world()
        agent2.handle_reply(th2, "Not a fit, please remove us.", tools2)
        self.assertEqual(th2["state"]["reply_status"], "not_interested")
        self.assertEqual(calls2["suppressed"], ["info@dayoneconsulting.in"])
        # High: maybe -> a human, not force-classified, nothing sent
        agent3, th3, tools3, calls3 = self._agent_world()
        agent3.handle_reply(th3, "Maybe next quarter, let's see how things go.", tools3)
        self.assertEqual(th3["state"]["reply_status"], "maybe")
        self.assertTrue(th3["needs_human"]); self.assertEqual(calls3["sent"], [])
        self.assertIn("stay silent", [e["action"] for e in th3["log"]])

    def test_scheduling_to_booked_meeting(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        agent, th, tools, calls = self._agent_world()
        agent.handle_reply(th, "Interested, happy to chat.", tools)
        r = agent.handle_reply(th, "Thursday 11 works for me, see you then.", tools)
        self.assertEqual(r["label"], "confirms_time")
        # three slots were offered and the rule reader cannot tell which: a human, never a guess
        self.assertEqual(calls["booked"], []); self.assertTrue(th["needs_human"])
        agent, th, tools, calls = self._agent_world(slots=["2026-12-24T11:00:00+05:30"])
        agent.handle_reply(th, "Interested, happy to chat.", tools)
        agent.handle_reply(th, "That works, book it.", tools)
        self.assertEqual(calls["booked"], ["2026-12-24T11:00:00+05:30"])
        st = th["state"]
        self.assertEqual((st["meeting_status"], st["crm_logged"], th["status"]), ("confirmed", True, "booked"))

    def test_counter_proposal_never_reoffers_and_caps(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        agent, th, tools, calls = self._agent_world()
        agent.handle_reply(th, "Interested, happy to chat.", tools)
        first = list(th["state"]["times_proposed"])
        agent.handle_reply(th, "None of those, how about next week instead?", tools)
        self.assertEqual(th["state"]["reply_round"], 1)
        self.assertFalse(set(first) & set(th["state"]["times_proposed"]))   # rejected times not re-offered
        for _ in range(3):
            agent.handle_reply(th, "How about another day instead?", tools)
        self.assertIn("counter-proposals", th["needs_human"])

    def test_four_tool_failure_table_session5(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        # check_calendar times out: retried (3), then escalated
        agent, th, tools, calls = self._agent_world(fail={"check_calendar": "transient"})
        agent.handle_reply(th, "Interested, happy to chat.", tools)
        self.assertEqual(calls["cal"], 4); self.assertIn("check_calendar", th["needs_human"])
        # send_email fails: retried, then skipped, the thread goes on
        agent, th, tools, calls = self._agent_world(fail={"send_email": "permanent"})
        agent.handle_reply(th, "Interested, happy to chat.", tools)
        self.assertIn("skip", th["log"][-1]["detail"]); self.assertEqual(th["status"], "open")
        # book_meeting permanent error: abort, zero retries
        agent, th, tools, calls = self._agent_world(slots=["2026-12-24T11:00:00+05:30"],
                                                    fail={"book_meeting": "permanent"})
        agent.handle_reply(th, "Interested, happy to chat.", tools)
        agent.handle_reply(th, "That works, book it.", tools)
        self.assertEqual(th["status"], "aborted")
        self.assertFalse([e for e in th["log"] if e["action"] == "book_meeting" and "retry" in e["detail"]])
        # update_crm fails after booking: escalated the same cycle
        agent, th, tools, calls = self._agent_world(slots=["2026-12-24T11:00:00+05:30"],
                                                    fail={"update_crm": "transient"})
        agent.handle_reply(th, "Interested, happy to chat.", tools)
        agent.handle_reply(th, "That works, book it.", tools)
        self.assertEqual(th["state"]["meeting_status"], "confirmed"); self.assertFalse(th["state"]["crm_logged"])
        self.assertIn("update_crm", th["needs_human"])

    def test_b2b_check_is_strict(self):
        from core import scoring
        pg = lambda t, u="https://x.com/": {u: {"text": t, "links": []}}
        yes = lambda t, c=None, u="https://x.com/": scoring.b2b_evidence(pg(t, u), c)[0]
        no = lambda t, c=None: scoring.b2b_evidence(pg(t), c)[1]
        # real phrasings that count
        self.assertTrue(yes("Reconciliation software that finance teams use to close the books in days."))
        self.assertTrue(yes("Conduct | The agentic platform for high-velocity enterprise IT"))
        self.assertTrue(yes("lemlist is built for sales and growth teams who want to close deals.", "lemlist"))
        self.assertTrue(yes("Enterprise adds SSO, RBAC, audit logs, and support on top."))
        # thin sentences seen live (Solid, Stag) do not count
        self.assertFalse(yes("Six recruiting agencies want our tool for saving profiles."))
        self.assertFalse(yes("Teams and agents should work together."))
        # a blog or job page is not a product description
        self.assertFalse(yes("Contract software for legal teams.", u="https://x.com/blog/post"))
        # hardware in the homepage title is a NO, with the reason
        n = no("Photonic Quantum Computers for AI | ORCA Computing\nmore")
        self.assertEqual(n["why"], "hardware")
        self.assertIsNone(no("Make your hardware easier to sell.\nSoftware for brands."))

    def test_evidence_map_from_the_deck(self):
        """Session 2, "The Evidence Map - Sprinto": each question, its pages, limit, fallback and short-circuit."""
        def run(site, **kw):
            srv = serve(ThreadingHTTPServer(("127.0.0.1", 0), type("S", (Fixture,), {"SITE": site})))
            scraper.ALLOW_PRIVATE, scraper.DELAY = True, 0
            try:
                return scoring.research("127.0.0.1", f"http://127.0.0.1:{srv.server_port}/", **kw)
            finally:
                scraper.ALLOW_PRIVATE = False
                srv.shutdown()
                srv.server_close()
        robots = {"/robots.txt": "User-agent: *\nAllow: /\n"}
        # B2B SaaS? NO -> disqualify and stop (its one fetch, /about, found no business buyer)
        shop = run({**robots, "/": "<p>Fresh snacks for you and your family. Shop now and get free delivery today.</p>"
                                    "<a href='/about'>About</a><a href='/careers'>Careers</a>",
                    "/about": "<p>We started in a small kitchen and still bake every batch by hand today.</p>"})
        self.assertEqual(shop["band"], "drop")
        self.assertTrue(shop["flags"][0].startswith("Not B2B SaaS"))
        self.assertIn("short-circuit: not B2B SaaS", shop["telemetry"]["stopped"])
        self.assertEqual(shop["telemetry"]["extra_fetches"], 1)  # never reached /careers
        self.assertEqual(app.outcome(shop)["status"], "rejected")
        # B2B SaaS? unanswered -> manual review: not ICP-fit, so no Hunter lookup and no draft
        vague = run({**robots, "/": "<p>We make the future of work brighter for everyone, everywhere, every single day.</p>"},
                    news_stage="Series A")
        self.assertEqual(vague["evidence_map"][1]["answer"], "unanswered")
        self.assertFalse(vague["icp"]["fit"])
        self.assertTrue(any("manual review" in f for f in vague["flags"]))
        os.environ["HUNTER_API_KEY"] = "test"
        try:
            note = hunter.enrich(dict(vague, band="review"), scoring.LADDER, get=lambda u: self.fail("no lookup"))
        finally:
            os.environ.pop("HUNTER_API_KEY", None)
        self.assertIn("not ICP-fit", note)
        self.assertIn("Not ICP-fit", drafting.make_draft(self.store, dict(vague, band="review"))[1])
        # B2B SaaS? yes (product + business buyer in one sentence); Right stage? via 5+ open roles
        jobs_page = "".join(f"<a href='/careers/role-{i}'>Role {i}</a>" for i in range(6))
        b2b = run({**robots, "/": "<p>Reconciliation software that finance teams use to close the books in days.</p>"
                                  "<a href='/careers'>Careers</a><a href='/security'>Security</a>",
                   "/security": "<p>We encrypt data at rest and in transit and run annual penetration tests.</p>",
                   "/careers": "<p>Join us: we are growing fast across three continents this year.</p>" + jobs_page})
        answers = {q["question"]: q["answer"] for q in b2b["evidence_map"]}
        self.assertEqual(answers, {"Already certified?": "no", "B2B SaaS?": "yes", "Right stage?": "yes"})
        self.assertIn("6 open roles", b2b["evidence_map"][2]["evidence"])
        self.assertTrue(b2b["icp"]["fit"] or b2b["band"] == "drop")
        self.assertEqual(b2b["telemetry"]["loop"][:2], ["certified -> /security", "stage -> /careers"])
        # Right stage? via an enterprise tier on pricing; unanswered only ranks lower, never drops
        priced = run({**robots, "/": "<p>Contract software for legal teams at growing companies everywhere.</p>"
                                     "<a href='/pricing'>Pricing</a>",
                      "/pricing": "<h3>Starter</h3><h3>Enterprise</h3><p>Talk to us about SSO, audit logs and more.</p>"})
        self.assertIn("enterprise tier", priced["evidence_map"][2]["evidence"])
        bare = run({**robots, "/": "<p>Contract software for legal teams at growing companies everywhere.</p>"})
        self.assertFalse(bare["icp"]["stage_confirmed"])
        self.assertTrue(any("ranked lower" in f for f in bare["flags"]))
        # Rubric 1 from the news: vague words pass only to be confirmed on the homepage; an IPO filing does not
        ev = lambda title, desc="": dict(discovery.funding_event(title, desc), headline=title, description=desc)
        ok, why = discovery.rubric1(ev("Serval raises $75M Series C for AI agents"), 10, None)
        self.assertTrue(ok)
        self.assertIn("confirm on the homepage", why)
        self.assertFalse(discovery.rubric1(ev("Acko raises $60M Series C ahead of its DRHP filing", "insurtech"), 10, None)[0])
        self.assertFalse(discovery.rubric1(ev("Prozo raises $20M Series B", "the logistics and warehousing startup will expand"), 10, None)[0])

    def test_run_keeps_researching_until_five_icp_fit(self):
        """Owner (22 Dec): at least 5 ICP-fit a run. Batches continue until 5 fit, or the cap, or no candidates."""
        queue = [{"id": f"c{i}", "company": f"C{i}", "domain": f"c{i}.example", "status": "shortlisted"} for i in range(30)]
        researched = []

        def fake_research(store, domain, discovered=None, hunter_budget=None):
            researched.append(domain)
            next(r for r in queue if r["id"] == discovered)["status"] = "scored"
            return {"icp": {"fit": int(domain[1:].split(".")[0]) % 3 == 0}}, ""  # every third company fits
        real = (app.discovery.discover, app.discovery.shortlist, app.research)
        app.discovery.discover = lambda store, log=None: []
        app.discovery.shortlist = lambda store, n: [r for r in queue if r["status"] == "shortlisted"][:n]
        app.research = fake_research
        try:
            app.run_pipeline(self.store, log=lambda *a: None, target=5, cap=40)
            self.assertEqual(app.RUN["icp_fit"], 5)
            self.assertEqual(len(researched), 13)  # c0, c3, c6, c9, c12 fit: stops right after the fifth
            self.assertEqual(app.RUN["step"], "Finished")
            for r in queue:
                r["status"] = "shortlisted"
            researched.clear()
            app.run_pipeline(self.store, log=lambda *a: None, target=5, cap=7)
            self.assertEqual(len(researched), 7)
            self.assertIn("7-company limit", app.RUN["step"])
        finally:
            app.discovery.discover, app.discovery.shortlist, app.research = real

    def test_run_goes_back_to_older_news(self):
        """23 Dec: with every new story already seen, the run ended at 0. It now reads older feed pages."""
        calls = []

        def fake_discover(store, feed_urls=None, log=None):
            if not feed_urls:
                return []
            calls.append(feed_urls[0])
            row = {"id": f"o{len(calls)}", "company": f"Old{len(calls)}", "domain": f"o{len(calls)}.example",
                   "status": "shortlisted"}
            store.put("discovered", row["id"], row)
            return [row]

        def fake_research(store, domain, discovered=None, hunter_budget=None):
            store.put("discovered", discovered, dict(store.get("discovered", discovered), status="scored", icp_fit=True))
            return {"icp": {"fit": True}}, ""
        for r in self.store.all("discovered"):
            self.store.put("discovered", r["id"], dict(r, status="rejected"))
        with mock.patch.object(app.discovery, "discover", fake_discover), \
                mock.patch.object(app, "research", fake_research), mock.patch.dict(os.environ, {"FUNDING_FEEDS": ""}):
            app.run_pipeline(self.store, n=10, log=lambda *a: None, target=5, cap=40)
            self.assertIsNone(app.RUN["error"])
            self.assertEqual((app.RUN["shortlisted"], app.RUN["older"], app.RUN["icp_fit"]), (10, 10, 5))
            self.assertEqual(self.store.get("meta", "archive")["page"], 7)  # page 6 done, page 7 not finished
            with mock.patch.object(app.discovery, "discover", lambda store, feed_urls=None, log=None: []):
                for r in self.store.all("discovered"):
                    self.store.put("discovered", r["id"], dict(r, status="scored"))
                app.run_pipeline(self.store, n=10, log=lambda *a: None, target=5, cap=40)
            self.assertFalse(app.RUN["running"])  # nothing anywhere: stops at the page limit
            self.assertEqual(self.store.get("meta", "archive")["page"], 7 + app.ARCHIVE_PAGES)

    def test_hunter_climbs_the_ladder(self):
        """Site named a CTO without an address; Hunter has the Head of Security: Rubric 3 takes rung 1."""
        lead = {"domain": "acme.example", "band": "qualify", "icp": {"fit": True}, "flags": [],
                "contact": {"name": "Ann Bell", "title": "CTO", "rank": 3, "email": None, "url": "site"}}
        data = {"data": {"emails": [
            {"value": "kim@acme.example", "first_name": "Kim", "last_name": "Ng", "position": "Head of Security", "confidence": 95}]}}
        os.environ["HUNTER_API_KEY"] = "test"
        try:
            hunter.enrich(lead, scoring.LADDER, get=lambda u: data)
        finally:
            os.environ.pop("HUNTER_API_KEY", None)
        self.assertEqual((lead["contact"]["name"], lead["contact"]["rank"]), ("Kim Ng", 1))
        self.assertIn("Ann Bell", lead["contact"]["site_named"])

    def test_daily_record_csv(self):
        lead = dict(self.store.get("leads", "finedge.example"), source="live_scrape", band="review",
                    company="=HYPERLINK(\"x\")")
        self.store.put("leads", lead["id"], lead)
        with urllib.request.urlopen(self.base + "/api/daily-record.csv") as r:
            text = r.read().decode("utf-8-sig")
        self.assertTrue(text.startswith("company,domain,funding,score,band,contact"))
        self.assertIn("'=HYPERLINK", text)  # a formula from scraped text is neutralised
        self.assertNotIn("ledgerloop", text)  # demo rows are not part of the daily record

    def test_hosted_mode_is_open_but_checks_host(self):
        # owner's choice (22 Dec 2026): no login; the Host check still blocks DNS rebinding
        os.environ["RENDER_EXTERNAL_HOSTNAME"] = "control-tower-6m77.onrender.com"
        srv = serve(app.make_server(self.store, 0))
        base = f"http://127.0.0.1:{srv.server_port}"

        def get(path, host=None):
            h = {"Host": host} if host else {}
            try:
                with urllib.request.urlopen(urllib.request.Request(base + path, headers=h)) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                e.close()
                return e.code
        try:
            self.assertEqual(get("/healthz"), 200)
            self.assertEqual(get("/api/state"), 200)
            self.assertEqual(get("/api/state", host="control-tower-6m77.onrender.com"), 200)
            self.assertEqual(get("/api/state", host="evil.example"), 403)
        finally:
            os.environ.pop("RENDER_EXTERNAL_HOSTNAME", None)
            srv.shutdown()
            srv.server_close()

    def test_website_finding_from_live_run(self):
        # 22 Dec 2026 live run: ASTRM Intelligence Labs tried only astrmintelligencelabs.*
        c = discovery.domain_candidates("ASTRM Intelligence Labs")
        self.assertIn("astrm.ai", c)
        self.assertEqual(discovery.domain_candidates("Sugar.fit"), ["sugar.fit"])
        self.assertLessEqual(len(c), 12)
        # Acko: news says "insurtech", homepage says "insurance"
        self.assertTrue(discovery._mentions("insurtech", "acko insurance | buy car insurance"))
        self.assertFalse(discovery._mentions("insurtech", "acko groceries"))

        class Fake:  # apex fails (no DNS), www works; a JS-only site is reported, not accepted
            def __init__(self, domain, base=None):
                self.domain, self.base = domain, base or f"https://{domain}/"

            def load_robots(self):
                if self.base == "https://acme.com/":
                    raise scraper.ScrapeError("robots_unreadable:dns_failed")
                if "acme.ai" in self.base:
                    raise scraper.ScrapeError("empty_shell_needs_browser")

            def read(self, url):
                return {"text": "Acme Payroll: payroll software for finance teams", "links": []}
        real = discovery.Site
        discovery.Site = Fake
        try:
            d, why = discovery.probe_domain("Acme", "Acme raises $20M Series A for payroll software")
            self.assertEqual(d, "acme.com")  # found on www.acme.com
            d, why = discovery.probe_domain("Acme", "Acme raises $20M for drones")
            self.assertIsNone(d)
            self.assertIn("acme.ai (empty_shell_needs_browser)", why)  # the reviewer sees what was tried
        finally:
            discovery.Site = real

    def test_hunter_cap_per_run(self):
        from core import hunter
        data = {"data": {"emails": [{"value": "sam@a.example", "first_name": "Sam", "last_name": "Roy",
                                     "position": "CTO", "confidence": 90}]}}
        calls = []
        os.environ["HUNTER_API_KEY"] = "test"
        try:
            budget = {"left": 2}
            for i in range(3):
                lead = {"domain": f"a{i}.example", "band": "review", "contact": None, "flags": []}
                note = hunter.enrich(lead, scoring.LADDER, get=lambda u: calls.append(u) or data, budget=budget)
            self.assertEqual(len(calls), 2)
            self.assertIn("limit=10&", calls[0])  # the plan's maximum: 20 was refused with HTTP 400
            self.assertIn("seniority=senior%2Cexecutive", calls[0])
            self.assertIn("used up", note)
            self.assertEqual(hunter.PER_RUN, 15)

            # live run 22 Dec: "Hunter.io failed (HTTPError)" hid the reason; show Hunter's own message
            import io

            def refuse(url):
                body = io.BytesIO(b'{"errors":[{"id":"authentication_failed","details":"No user found for the API key supplied"}]}')
                raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, body)
            lead = {"domain": "b.example", "band": "review", "contact": None, "flags": []}
            note = hunter.enrich(lead, scoring.LADDER, get=refuse)
            self.assertIn("HTTP 401: authentication_failed No user found", note)
            self.assertNotIn("test", note)  # the key never appears
        finally:
            os.environ.pop("HUNTER_API_KEY", None)

    def test_metrics_maths(self):
        rows = [{"decision": "approved", "score": 0}, {"decision": "rejected", "score": 100}]
        self.assertIsNone(metrics.summarise(rows, 5)["score"])
        self.assertEqual(metrics.summarise(rows, 2)["score"], 50)
        self.assertEqual(metrics.queue_cost(100)["lakh"], 6.4)


if __name__ == "__main__":
    unittest.main()
