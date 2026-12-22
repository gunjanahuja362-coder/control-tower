"""Outward mail: Gmail OAuth, lab test inbox only (or a local .eml dry run).
Resend is used only for the internal "drafts waiting" alert."""
import base64
import json
import os
import time
import urllib.parse
import urllib.request
from email.message import EmailMessage


from core import google


def mode():
    return "gmail_lab" if os.getenv("TEST_INBOX") and google.ready() else "dry_run"


def _post(url, data, headers):
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.load(res)


def send(intended, subject, body, outbox="outbox"):
    """Never delivers to the prospect: the intended address is only noted."""
    msg = EmailMessage()
    msg["To"] = os.getenv("TEST_INBOX") or "test-inbox@example.com"
    msg["Subject"] = "[LAB] " + " ".join(subject.split())
    msg["X-Intended-Recipient"] = " ".join((intended or "not found").split())
    msg.set_content(body)
    if mode() == "dry_run":
        os.makedirs(outbox, exist_ok=True)
        path = os.path.join(outbox, f"{time.time_ns()}.eml")
        with open(path, "wb") as f:
            f.write(msg.as_bytes())
        return {"mode": "dry_run", "to": msg["To"], "ref": path, "thread": None, "subject": msg["Subject"]}
    sent = google.send(msg["To"], msg["Subject"], body)
    return {"mode": "gmail_lab", "to": msg["To"], "ref": sent["id"], "thread": sent["thread"],
            "message_id": sent["message_id"], "subject": msg["Subject"]}


def alert(pending):
    """Internal review-queue alert only. The recipient comes from the environment."""
    key, to, sender = (os.getenv(k) for k in ("RESEND_API_KEY", "ALERT_TO", "ALERT_FROM"))
    if not (key and to and sender):
        return "Alert not sent: set RESEND_API_KEY, ALERT_TO and ALERT_FROM."
    _post("https://api.resend.com/emails", json.dumps({
        "from": sender, "to": [to], "subject": f"{pending} drafts waiting for review",
        "text": "Open the Control Tower /review screen."}).encode(),
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    return "Alert sent."
