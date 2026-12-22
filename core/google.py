"""Google: dashboard sign-in, Gmail (send in a thread, read replies) and Calendar (free slots, invites).

One OAuth client (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET). The owner signs in once; the same consent
grants Gmail and Calendar, and the refresh token is kept in the store (meta/google) so the agent can
work in the background. Mail still goes only to TEST_INBOX (hard rule 2): this module sends to the
address it is given, and core.mail / core.runner only ever give it TEST_INBOX.
Standard library only.
"""
import base64
import datetime
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from email.message import EmailMessage

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
SCOPES = ("openid email https://www.googleapis.com/auth/gmail.send "
          "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/calendar.events")
SLOT_MINUTES = 30
WORK_HOURS = (10, 18)          # India time; slots start on the hour
STORE = None                   # set by app.py: where the owner's grant is kept
_CACHE = {"token": None, "exp": 0}
_LOCK = threading.Lock()


class GoogleError(Exception):
    def __init__(self, msg, permanent=False):
        super().__init__(msg)
        self.permanent = permanent


def client():
    cid = os.getenv("GOOGLE_CLIENT_ID") or os.getenv("GMAIL_CLIENT_ID")
    sec = os.getenv("GOOGLE_CLIENT_SECRET") or os.getenv("GMAIL_CLIENT_SECRET")
    return (cid.strip(), sec.strip()) if cid and sec else (None, None)


def configured():
    return all(client())


def grant():
    g = STORE.get("meta", "google") if STORE else None
    if g and g.get("refresh_token"):
        return g
    if os.getenv("GMAIL_REFRESH_TOKEN"):
        return {"refresh_token": os.environ["GMAIL_REFRESH_TOKEN"], "email": os.getenv("GMAIL_SENDER"),
                "scopes": "gmail.send"}
    return None


def ready(scope="gmail.send"):
    g = grant()
    return bool(configured() and g and scope in g.get("scopes", ""))


def auth_url(state, redirect):
    cid, _ = client()
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "state": state, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"})


def _form(url, fields):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        try:
            detail = json.load(e).get("error_description") or ""
        except Exception:
            detail = ""
        raise GoogleError(f"Google token endpoint said {e.code} {detail}".strip(), permanent=e.code < 500)


def exchange(code, redirect):
    """Code -> tokens and the signed-in address (from Google's userinfo, never from the page)."""
    cid, sec = client()
    tok = _form("https://oauth2.googleapis.com/token", {"code": code, "client_id": cid, "client_secret": sec,
                                                         "redirect_uri": redirect, "grant_type": "authorization_code"})
    info = _call("GET", "https://openidconnect.googleapis.com/v1/userinfo", token=tok["access_token"])
    if not info.get("email_verified"):
        raise GoogleError("Google says this address is not verified.", permanent=True)
    return tok, info["email"].lower()


def save_grant(tok, email):
    """Keep the owner's refresh token so Gmail and Calendar work after sign-in."""
    if not (STORE and tok.get("refresh_token")):
        return False
    STORE.put("meta", "google", {"refresh_token": tok["refresh_token"], "email": email,
                                 "scopes": tok.get("scope", ""), "at": datetime.datetime.now(IST).isoformat()})
    with _LOCK:
        _CACHE.update(token=tok.get("access_token"), exp=time.time() + int(tok.get("expires_in", 0)) - 60)
    return True


def access_token():
    with _LOCK:
        if _CACHE["token"] and time.time() < _CACHE["exp"]:
            return _CACHE["token"]
    g = grant()
    if not (configured() and g):
        raise GoogleError("Not connected to Google: the owner must sign in once.", permanent=True)
    cid, sec = client()
    tok = _form("https://oauth2.googleapis.com/token", {"client_id": cid, "client_secret": sec,
                                                         "refresh_token": g["refresh_token"], "grant_type": "refresh_token"})
    with _LOCK:
        _CACHE.update(token=tok["access_token"], exp=time.time() + int(tok.get("expires_in", 3600)) - 60)
    return tok["access_token"]


def _call(method, url, body=None, token=None):
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token or access_token()}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            raw = res.read()
        return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        # 429 and 5xx are worth a retry; other 4xx will fail the same way again
        raise GoogleError(f"Google API {e.code} {msg}".strip(), permanent=e.code < 500 and e.code != 429)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise GoogleError(f"network: {type(e).__name__}")


# ---------- Gmail ----------

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


def send(to, subject, body, thread_id=None, in_reply_to=None):
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = " ".join(subject.split())
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)
    payload = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if thread_id:
        payload["threadId"] = thread_id
    sent = _call("POST", f"{GMAIL}/messages/send", payload)
    meta = _call("GET", f"{GMAIL}/messages/{sent['id']}?format=metadata&metadataHeaders=Message-ID")
    mid = next((h["value"] for h in meta.get("payload", {}).get("headers", []) if h["name"].lower() == "message-id"), None)
    return {"id": sent["id"], "thread": sent.get("threadId"), "message_id": mid}


def _text(part):
    if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(part["body"]["data"] + "==").decode("utf-8", "replace")
    for p in part.get("parts", []) or []:
        t = _text(p)
        if t:
            return t
    return ""


def strip_quoted(text):
    """Keep only what the person wrote: drop the quoted earlier mail."""
    out = []
    for line in text.replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if s.startswith(">") or (s.startswith("On ") and s.endswith("wrote:")) or s.startswith("-----Original"):
            break
        out.append(line)
    return "\n".join(out).strip()


def thread_messages(thread_id):
    data = _call("GET", f"{GMAIL}/threads/{thread_id}?format=full")
    out = []
    for m in data.get("messages", []):
        headers = {h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])}
        out.append({"id": m["id"], "from": headers.get("from", ""), "message_id": headers.get("message-id"),
                    "at": int(m.get("internalDate", 0)) / 1000, "body": strip_quoted(_text(m.get("payload", {})))})
    return out


# ---------- Calendar ----------

CAL = "https://www.googleapis.com/calendar/v3/calendars/primary"


def busy(start, end):
    q = urllib.parse.urlencode({"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                                "orderBy": "startTime", "maxResults": "250"})
    spans = []
    for ev in _call("GET", f"{CAL}/events?{q}").get("items", []):
        s, e = ev.get("start", {}).get("dateTime"), ev.get("end", {}).get("dateTime")
        if s and e and ev.get("transparency") != "transparent" and ev.get("status") != "cancelled":
            spans.append((datetime.datetime.fromisoformat(s), datetime.datetime.fromisoformat(e)))
    return spans


def _clash(start, spans):
    end = start + datetime.timedelta(minutes=SLOT_MINUTES)
    return any(s < end and start < e for s, e in spans)


def free_slots(after_iso, n=6, days=14):
    """Weekday slots in working hours (India time), at most two a day so the offer spans days."""
    after = datetime.datetime.fromisoformat(after_iso).astimezone(IST)
    spans = busy(after, after + datetime.timedelta(days=days))
    out, day = [], after.date()
    while len(out) < n and day <= (after + datetime.timedelta(days=days)).date():
        if day.weekday() < 5:
            picked = 0
            for h in (11, 15, 17, 10, 12, 14, 16):
                if not (WORK_HOURS[0] <= h < WORK_HOURS[1]):
                    continue
                t = datetime.datetime(day.year, day.month, day.day, h, tzinfo=IST)
                if t > after and not _clash(t, spans):
                    out.append(t.isoformat())
                    picked += 1
                    if picked == 2 or len(out) == n:
                        break
        day += datetime.timedelta(days=1)
    return sorted(out)


def is_free(iso):
    t = datetime.datetime.fromisoformat(iso)
    return not _clash(t, busy(t - datetime.timedelta(hours=1), t + datetime.timedelta(hours=1)))


def book(summary, iso, attendee, description=""):
    start = datetime.datetime.fromisoformat(iso)
    end = start + datetime.timedelta(minutes=SLOT_MINUTES)
    ev = _call("POST", f"{CAL}/events?sendUpdates=all&conferenceDataVersion=1", {
        "summary": summary, "description": description,
        "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Kolkata"},
        "end": {"dateTime": end.isoformat(), "timeZone": "Asia/Kolkata"},
        "attendees": [{"email": attendee}],
        "conferenceData": {"createRequest": {"requestId": uuid.uuid4().hex,
                                             "conferenceSolutionKey": {"type": "hangoutsMeet"}}}})
    return {"id": ev.get("id"), "link": ev.get("htmlLink"), "meet": ev.get("hangoutLink")}
