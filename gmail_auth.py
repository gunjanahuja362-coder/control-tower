#!/usr/bin/env python3
"""One-time Gmail approval. Needs a Google OAuth client of type "Desktop app" in .env.
Prints the refresh token to paste into .env. Asks only for permission to send."""
import json
import os
import secrets
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

import app  # loads .env

cid, secret = os.environ["GMAIL_CLIENT_ID"], os.environ["GMAIL_CLIENT_SECRET"]
state, result = secrets.token_urlsafe(16), {}


class Callback(BaseHTTPRequestHandler):
    def do_GET(self):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        if q.get("state") == state:
            result.update(q)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Done. You can close this tab.")

    def log_message(self, *a):
        pass


server = HTTPServer(("127.0.0.1", 0), Callback)
redirect = f"http://127.0.0.1:{server.server_port}"
url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
    "client_id": cid, "redirect_uri": redirect, "response_type": "code", "state": state,
    "scope": "https://www.googleapis.com/auth/gmail.send", "access_type": "offline", "prompt": "consent"})
print("Open this link and approve:\n" + url)
webbrowser.open(url)
while not result:
    server.handle_request()
data = urllib.parse.urlencode({"client_id": cid, "client_secret": secret, "code": result["code"],
                               "redirect_uri": redirect, "grant_type": "authorization_code"}).encode()
with urllib.request.urlopen("https://oauth2.googleapis.com/token", data=data) as res:
    print("\nAdd to .env:\nGMAIL_REFRESH_TOKEN=" + json.load(res)["refresh_token"])
