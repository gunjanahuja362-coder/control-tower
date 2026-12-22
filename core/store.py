"""Storage. Every record is a JSON document in (collection, id).

SQLite is the default. Supabase (PostgREST) is used when SUPABASE_URL and
SUPABASE_KEY are set; create the table first (SQL in README). A Neon or other
adapter only needs put / get / all / delete.
"""
import json
import os
import sqlite3
import threading
import urllib.parse
import urllib.request


STATUS = {}  # which store is in use, for the live page


class SQLiteStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        self.db.execute("create table if not exists records("
                        "collection text, id text, data text, primary key(collection,id))")
        self.db.commit()

    def put(self, collection, id, data):
        with self.lock:
            self.db.execute("insert or replace into records values(?,?,?)",
                            (collection, id, json.dumps(data)))
            self.db.commit()

    def get(self, collection, id):
        with self.lock:
            row = self.db.execute("select data from records where collection=? and id=?",
                                  (collection, id)).fetchone()
        return json.loads(row[0]) if row else None

    def all(self, collection):
        with self.lock:
            rows = self.db.execute("select data from records where collection=?",
                                   (collection,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def delete(self, collection, id):
        with self.lock:
            self.db.execute("delete from records where collection=? and id=?", (collection, id))
            self.db.commit()

    def close(self):  # Windows cannot delete or move an open database file
        with self.lock:
            self.db.close()


class SupabaseStore:
    def __init__(self, url, key):
        self.base = url.rstrip("/") + "/rest/v1/records"
        self.key = key

    def _call(self, method, query="", body=None, prefer=None):
        headers = {"apikey": self.key, "Authorization": f"Bearer {self.key}",
                   "Content-Type": "application/json"}
        if prefer:
            headers["Prefer"] = prefer
        req = urllib.request.Request(self.base + query, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=20) as res:
            raw = res.read()
        return json.loads(raw) if raw else []

    @staticmethod
    def _eq(value):
        return "eq." + urllib.parse.quote(value, safe="")

    def put(self, collection, id, data):
        self._call("POST", "?on_conflict=collection,id",
                   {"collection": collection, "id": id, "data": data},
                   "resolution=merge-duplicates")

    def get(self, collection, id):
        rows = self._call("GET", f"?select=data&collection={self._eq(collection)}&id={self._eq(id)}")
        return rows[0]["data"] if rows else None

    def all(self, collection):
        out, offset = [], 0
        while True:  # PostgREST caps page size
            rows = self._call("GET", f"?select=data&collection={self._eq(collection)}"
                                     f"&order=id&limit=1000&offset={offset}")
            out += [r["data"] for r in rows]
            if len(rows) < 1000:
                return out
            offset += 1000

    def delete(self, collection, id):
        self._call("DELETE", f"?collection={self._eq(collection)}&id={self._eq(id)}")


class NeonStore:
    """Neon Postgres over its serverless HTTP SQL endpoint (no driver needed: standard library only).
    DATABASE_URL is the connection string from the Neon console; it never leaves the server."""

    def __init__(self, url):
        self.url = url.strip()
        host = urllib.parse.urlsplit(self.url).hostname
        self.endpoint = f"https://{host}/sql"
        self.cache, self.lock = {}, threading.Lock()
        STATUS["store"] = "neon"
        self._sql("create table if not exists records(collection text, id text, data jsonb, "
                  "primary key(collection, id))")

    def _sql(self, query, params=()):
        req = urllib.request.Request(self.endpoint, method="POST",
                                     data=json.dumps({"query": query, "params": list(params)}).encode(),
                                     headers={"Neon-Connection-String": self.url, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.load(res).get("rows", [])

    # One app process owns the database, so reads come from an in-memory copy filled once per
    # collection and kept in step on every write (the pages read many collections per request).
    def _load(self, collection):
        with self.lock:
            if collection not in self.cache:
                rows = self._sql("select id, data from records where collection = $1", (collection,))
                self.cache[collection] = {r["id"]: _doc(r["data"]) for r in rows}
            return self.cache[collection]

    def put(self, collection, id, data):
        self._sql("insert into records values($1, $2, $3::jsonb) on conflict (collection, id) "
                  "do update set data = excluded.data", (collection, id, json.dumps(data)))
        self._load(collection)[id] = json.loads(json.dumps(data))

    def get(self, collection, id):
        v = self._load(collection).get(id)
        return json.loads(json.dumps(v)) if v is not None else None

    def all(self, collection):
        return [json.loads(json.dumps(v)) for v in self._load(collection).values()]

    def delete(self, collection, id):
        self._sql("delete from records where collection = $1 and id = $2", (collection, id))
        self._load(collection).pop(id, None)


def _doc(v):
    return json.loads(v) if isinstance(v, str) else v


def database_url(raw):
    """Clean what people paste: spaces, quotes, a psql '...' wrapper. Returns (url, problem)."""
    v = (raw or "").strip()
    if v.lower().startswith("psql"):
        v = v[4:].strip()
    v = v.strip("'\"").strip()
    if not v:
        return None, None
    if not v.startswith(("postgres://", "postgresql://")):
        return None, "DATABASE_URL is set but does not start with postgresql:// (copy the connection string again)"
    return v, None


def url_from_parts(env=os.environ):
    """Build the Neon URL from PGHOST, PGUSER, PGDATABASE and PGPASSWORD (the standard Postgres names),
    so the password can be pasted alone. Returns None unless host and password are both set."""
    host, pw = (env.get("PGHOST") or "").strip(), (env.get("PGPASSWORD") or "").strip()
    if not (host and pw):
        return None
    user = urllib.parse.quote((env.get("PGUSER") or "neondb_owner").strip(), safe="")
    db = (env.get("PGDATABASE") or "neondb").strip()
    return f"postgresql://{user}:{urllib.parse.quote(pw, safe='')}@{host}/{db}?sslmode=require"


def open_store(path=None):
    url, problem = database_url(os.getenv("DATABASE_URL"))
    if not url and url_from_parts():
        url, problem = url_from_parts(), None
    if "DATABASE_URL" in os.environ and not url and not problem:
        problem = "DATABASE_URL is empty (paste the Neon connection string)"
    if problem:
        STATUS["fallback"] = problem + "; data is NOT persistent"
    if url:
        try:
            return NeonStore(url)
        except Exception as e:  # never take the app down: say so loudly and keep working on SQLite
            import sys
            detail = getattr(e, "code", "") or getattr(e, "reason", "")
            print(f"Neon unavailable ({type(e).__name__} {detail}); using SQLite", file=sys.stderr)
            STATUS["fallback"] = f"Neon unavailable ({type(e).__name__} {detail}); data is NOT persistent"
    if os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_KEY"):
        return SupabaseStore(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
    STATUS.setdefault("store", "sqlite")
    return SQLiteStore(path or os.getenv("TOWER_DB", "tower.db"))
