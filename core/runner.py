"""Runs the Session 4 agent against the real world: Gmail threads, Google Calendar, HubSpot.

- start_thread: after a human approved and sent the FIRST email, the conversation becomes a thread.
- poll: reads new replies in every open thread and lets core.agent decide (reply / stay silent /
  book / hand off). Replies go only to TEST_INBOX (hard rule 1 exception, owner 22 Dec 2026).
- Every reading is checked by a second reader (another model, or the keyword rules without a key);
  the share of disagreements is the Session 5 "disagreement score" graph.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request

from core import agent, drafting, google

POLL_SECONDS = int(os.getenv("POLL_SECONDS", "20"))
SECOND_MODEL = os.getenv("SECOND_MODEL", "claude-haiku-5-5")
LOCK = threading.Lock()
STATUS = {"last_poll": None, "error": None}


def inbox():
    return os.getenv("TEST_INBOX") or "test-inbox@example.com"


def start_thread(store, lead, draft, delivery):
    th = agent.new_thread(lead, draft, inbox())
    th.update(to_intended=(lead.get("contact") or {}).get("email"), domain=lead.get("domain"),
              subject=delivery.get("subject") or draft["subject"], gmail_thread=delivery.get("thread"),
              last_message_id=delivery.get("message_id"), seen=[delivery.get("ref")], mode=delivery.get("mode"),
              last_out_at=agent.now_ist().isoformat())
    th["messages"].append({"dir": "out", "at": th["last_out_at"], "body": draft["body"], "purpose": "first email",
                           "auto": False})
    agent.log(th, "send_email", f"first email, approved by a human ({delivery.get('mode')})")
    store.put("threads", th["id"], th)
    return th


# ---------- the four tools ----------

def suppressed(store, th):
    keys = [k for k in (th.get("to_intended"), th.get("domain")) if k]
    return any(store.get("suppressed", k) for k in keys)


def tools(store, th):
    def send_email(t, body):
        if drafting.is_excluded(store, t.get("domain") or "", t.get("company")):
            raise agent.ToolError("excluded domain (hard rule 4)", permanent=True)
        if t["state"]["reply_status"] != "not_interested" and suppressed(store, t):
            raise agent.ToolError("on the suppression list", permanent=True)
        if not google.ready():
            raise agent.ToolError("Gmail not connected", permanent=True)
        subj = t["subject"] if t["subject"].lower().startswith("re:") else "Re: " + t["subject"]
        try:
            sent = google.send(inbox(), subj, body, t.get("gmail_thread"), t.get("last_message_id"))
        except google.GoogleError as e:
            raise agent.ToolError(str(e), e.permanent)
        t["seen"].append(sent["id"])
        t["last_message_id"] = sent["message_id"] or t.get("last_message_id")
        return sent["id"]

    def check_calendar(after, n):
        try:
            return google.free_slots(after, n)
        except google.GoogleError as e:
            raise agent.ToolError(str(e), e.permanent)

    def is_free(iso):
        try:
            return google.is_free(iso)
        except google.GoogleError as e:
            raise agent.ToolError(str(e), e.permanent)

    def book_meeting(t, iso):
        try:
            return google.book(f"Sprinto x {t['company']}: compliance intro (lab demo)", iso, inbox(),
                               f"Booked by the Control Tower agent for {t['company']} "
                               f"(contact: {t.get('contact') or 'unknown'}). Lab mode: invite goes to the test inbox.")
        except google.GoogleError as e:
            raise agent.ToolError(str(e), e.permanent)

    def update_crm(t):
        return crm_log(store, t)

    def suppress(address):
        for k in {address if address != inbox() else None, th.get("to_intended"), th.get("domain")} - {None}:
            store.put("suppressed", k, {"id": k, "company": th.get("company"), "at": agent.now_ist().isoformat()})

    return {"send_email": send_email, "check_calendar": check_calendar, "is_free": is_free,
            "book_meeting": book_meeting, "update_crm": update_crm, "suppress": suppress}


# ---------- CRM: HubSpot when HUBSPOT_TOKEN is set, else a local record ----------

def _hubspot(method, path, body=None):
    req = urllib.request.Request("https://api.hubapi.com" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {os.environ['HUBSPOT_TOKEN'].strip()}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            raw = res.read()
        return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raise agent.ToolError(f"HubSpot {e.code}", permanent=e.code < 500 and e.code != 429)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise agent.ToolError(f"HubSpot network: {type(e).__name__}")


def crm_summary(t):
    st, m = t["state"], t.get("meeting") or {}
    when = agent.fmt(m["at"]) if m.get("at") else "no meeting"
    return (f"Control Tower agent. Reply: {st['reply_status']}. Meeting: {st['meeting_status']} ({when}). "
            f"Contact: {t.get('contact') or 'unknown'}. Lab mode: all mail went to the test inbox.")


def crm_log(store, t):
    rec = {"id": t["id"], "company": t["company"], "domain": t.get("domain"), "summary": crm_summary(t),
           "at": agent.now_ist().isoformat(), "system": "local"}
    if os.getenv("HUBSPOT_TOKEN"):
        found = _hubspot("POST", "/crm/v3/objects/companies/search", {
            "filterGroups": [{"filters": [{"propertyName": "domain", "operator": "EQ", "value": t.get("domain") or ""}]}],
            "limit": 1}).get("results") if t.get("domain") else []
        props = {"name": t["company"], "domain": t.get("domain") or ""}
        if t["state"]["meeting_status"] == "confirmed":
            props["lifecyclestage"] = "salesqualifiedlead"
        if found:
            cid = found[0]["id"]
            _hubspot("PATCH", f"/crm/v3/objects/companies/{cid}", {"properties": props})
        else:
            cid = _hubspot("POST", "/crm/v3/objects/companies", {"properties": props})["id"]
        _hubspot("POST", "/crm/v3/objects/notes", {
            "properties": {"hs_note_body": rec["summary"], "hs_timestamp": int(time.time() * 1000)},
            "associations": [{"to": {"id": cid}, "types": [{"associationCategory": "HUBSPOT_DEFINED",
                                                            "associationTypeId": 190}]}]})
        rec.update(system="hubspot", hubspot_id=cid)
    store.put("crm", t["id"], rec)
    return rec.get("hubspot_id") or rec["id"]


# ---------- second reader (disagreement score) ----------

def second_reading(text, state):
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            payload = {"model": SECOND_MODEL, "max_tokens": 300,
                       "system": agent.READ_SYSTEM.format(today=agent.now_ist().strftime("%A %d %b %Y")),
                       "messages": [{"role": "user", "content": f"<state>{json.dumps(state)}</state>\n<reply>{text[:4000]}</reply>"}]}
            req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(payload).encode(),
                                         headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"],
                                                  "anthropic-version": "2023-06-01", "content-type": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as res:
                out = "".join(b.get("text", "") for b in json.load(res)["content"])
            label = json.loads(out[out.index("{"):out.rindex("}") + 1]).get("label")
            if label in agent.LABELS:
                return label, SECOND_MODEL
        except Exception:
            pass
    return agent.rule_read(text, state)["label"], "keyword rules"


def examples(store):
    rows = sorted(store.all("corrections"), key=lambda c: c["created_at"], reverse=True)
    return [{"before": c["draft"][:600], "after": (c.get("final") or "")[:600], "why": c.get("why")}
            for c in rows if c.get("final")][:3]


def handle(store, th, text, msg_at=None):
    """One inbound reply through the agent, plus the second reader."""
    before = dict(th["state"])
    if th.get("needs_human"):
        th.setdefault("handoffs", []).append(th.pop("needs_human"))
    reading = agent.handle_reply(th, text, tools(store, th), store, examples(store))
    second, who = second_reading(text, before)
    th["readings"][-1].update(second=second, second_by=who, agree=(second == reading["label"]))
    if msg_at:
        th["reply_seconds"] = round(max(0.0, time.time() - msg_at), 1)
    return reading


def poll(store):
    """Read new replies in every thread. Safe to call often; one poll at a time."""
    if not (google.ready("gmail.readonly") and LOCK.acquire(blocking=False)):
        return 0
    n = 0
    try:
        me = (google.grant() or {}).get("email", "").lower()
        for th in store.all("threads"):
            if not th.get("gmail_thread"):
                continue
            try:
                msgs = google.thread_messages(th["gmail_thread"])
            except google.GoogleError as e:
                STATUS["error"] = str(e)
                continue
            changed = False
            for m in sorted(msgs, key=lambda m: m["at"]):
                if m["id"] in th["seen"]:
                    continue
                th["seen"].append(m["id"])
                changed = True
                # the agent's own sends are already in "seen"; a message typed by hand from the sender's
                # Gmail counts as the prospect's reply in lab mode (owner, 22 Dec: "mail it from Gmail
                # to info"), unless SELF_REPLIES=off
                if me and me in m["from"].lower() and os.getenv("SELF_REPLIES", "on") == "off":
                    continue
                th["last_message_id"] = m["message_id"] or th.get("last_message_id")
                if th["status"] != "open":
                    th["messages"].append({"dir": "in", "at": agent.now_ist().isoformat(), "body": m["body"]})
                    agent.log(th, "stay silent", f"thread is {th['status']}: reply recorded, no auto-answer")
                    continue
                handle(store, th, m["body"] or "(empty reply)", m["at"])
                n += 1
            if agent.check_silence(th, tools(store, th)):
                changed = True
            if changed:
                store.put("threads", th["id"], th)
        STATUS.update(last_poll=agent.now_ist().isoformat(), error=None)
    finally:
        LOCK.release()
    return n


def poller(store, stop=None):
    while not (stop and stop.is_set()):
        try:
            poll(store)
        except Exception as e:  # keep the loop alive; show the problem on the live page
            STATUS["error"] = f"{type(e).__name__}: {e}"
        time.sleep(POLL_SECONDS)


# ---------- the live page's data ----------

def disagreement_series(threads):
    rows = sorted((r for t in threads for r in t["readings"] if "agree" in r), key=lambda r: r["at"])
    out, bad = [], 0
    for i, r in enumerate(rows, 1):
        bad += not r["agree"]
        out.append({"n": i, "at": r["at"], "pct": round(100 * bad / i)})
    return out


def store_status():
    from core import store as st
    return st.STATUS


def live(store):
    threads = sorted(store.all("threads"), key=lambda t: t["created_at"], reverse=True)
    sent = sum(1 for t in threads for m in t["messages"] if m["dir"] == "out")
    replies = sum(1 for t in threads for m in t["messages"] if m["dir"] == "in")
    times = [t["reply_seconds"] for t in threads if t.get("reply_seconds") is not None]
    meetings = [dict(t["meeting"], company=t["company"], contact=t.get("contact"), when=agent.fmt(t["meeting"]["at"]))
                for t in threads if t.get("meeting")]
    readings = sorted(({**r, "company": t["company"]} for t in threads for r in t["readings"]),
                      key=lambda r: r["at"], reverse=True)
    actions = sorted(({**e, "company": t["company"]} for t in threads for e in t["log"]),
                     key=lambda e: e["at"], reverse=True)[:80]
    g = google.grant() or {}
    return {"threads": threads, "readings": readings, "actions": actions, "meetings": meetings,
            "counters": {"emails_sent": sent, "replies": replies, "meetings": len(meetings),
                         "avg_reply_seconds": round(sum(times) / len(times), 1) if times else None,
                         "needs_human": sum(1 for t in threads if t.get("needs_human"))},
            "disagreement": disagreement_series(threads),
            "crm": sorted(store.all("crm"), key=lambda c: c["at"], reverse=True),
            "google": {"configured": google.configured(), "connected": bool(g), "email": g.get("email"),
                       "calendar": google.ready("calendar"), "read": google.ready("gmail.readonly")},
            "hubspot": bool(os.getenv("HUBSPOT_TOKEN")), "test_inbox": inbox(), "poll": dict(STATUS),
            "poll_seconds": POLL_SECONDS, "store": dict(store_status())}


def simulate_reply(store, thread_id, text):
    """Demo without waiting for Gmail: feed a typed reply through the same agent path (marked simulated)."""
    th = store.get("threads", thread_id)
    if not th:
        return None
    if th["status"] != "open":
        return {"label": None, "reason": f"thread is {th['status']}"}
    r = handle(store, th, text)
    for m in reversed(th["messages"]):
        if m["dir"] == "in":
            m["simulated"] = True
            break
    store.put("threads", th["id"], th)
    return r

