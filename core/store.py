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


def open_store(path=None):
    if os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_KEY"):
        return SupabaseStore(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])
    return SQLiteStore(path or os.getenv("TOWER_DB", "tower.db"))
