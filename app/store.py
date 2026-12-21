"""SQLite store: pages, chunks + embeddings, and a full-text index."""
import hashlib
import sqlite3
import threading
import time

import numpy as np

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS pages(
  url TEXT PRIMARY KEY, title TEXT, kind TEXT, source TEXT, captured TEXT,
  hash TEXT, etag TEXT, last_modified TEXT, checked REAL);
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY, url TEXT, ord INTEGER, text TEXT, emb BLOB);
CREATE INDEX IF NOT EXISTS chunks_url ON chunks(url, ord);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(text, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS links(src TEXT, url TEXT, PRIMARY KEY(src, url));
CREATE TABLE IF NOT EXISTS pdf_status(url TEXT PRIMARY KEY, ok INTEGER, checked REAL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lock = threading.RLock()
        self.version = 0  # goes up whenever stored text changes
        self.ids, self.matrix = np.empty(0, dtype=np.int64), np.empty((0, 0), dtype=np.float32)
        self.reload()

    def q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def run(self, sql, args=()):
        with self.lock, self.db:
            self.db.execute(sql, args)

    def get_meta(self, key, default=None):
        r = self.q("SELECT value FROM meta WHERE key=?", (key,))
        return r[0][0] if r else default

    def set_meta(self, key, value):
        self.run("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, str(value)))

    def page(self, url):
        r = self.q("SELECT * FROM pages WHERE url=?", (url,))
        return r[0] if r else None

    def save_page(self, url, title, kind, source, captured, text, links, chunker, embed, etag=None, last_modified=None):
        """Insert or update a page. Only changed text is re-embedded. Returns True if text changed."""
        digest = hashlib.sha256(f"{title}\n{text}".encode()).hexdigest()
        old = self.page(url)
        changed = not old or old["hash"] != digest
        if changed:
            pieces = chunker(title, text) if text else []
            reuse = {r["text"]: r["emb"] for r in self.q("SELECT text, emb FROM chunks WHERE url=?", (url,))}
            new = [p for p in pieces if p not in reuse]
            if new:
                reuse.update(zip(new, (v.astype(np.float32).tobytes() for v in embed(new))))
        with self.lock, self.db:
            if changed:
                self._drop_chunks(url)
                for i, p in enumerate(pieces):
                    cur = self.db.execute("INSERT INTO chunks(url,ord,text,emb) VALUES(?,?,?,?)", (url, i, p, reuse[p]))
                    self.db.execute("INSERT INTO fts(rowid,text) VALUES(?,?)", (cur.lastrowid, p))
            self.db.execute("DELETE FROM links WHERE src=?", (url,))
            self.db.executemany("INSERT OR IGNORE INTO links VALUES(?,?)", [(url, l) for l in links])
            self.db.execute("INSERT OR REPLACE INTO pages VALUES(?,?,?,?,?,?,?,?,?)",
                            (url, title, kind, source, captured, digest, etag, last_modified, time.time()))
        return changed

    def touch(self, url, captured=None):
        self.run("UPDATE pages SET checked=?, captured=COALESCE(?,captured) WHERE url=?", (time.time(), captured, url))

    def delete_page(self, url):
        with self.lock, self.db:
            self._drop_chunks(url)
            self.db.execute("DELETE FROM pages WHERE url=?", (url,))
            self.db.execute("DELETE FROM links WHERE src=?", (url,))

    def _drop_chunks(self, url):
        self.version += 1
        self.db.execute("DELETE FROM fts WHERE rowid IN (SELECT id FROM chunks WHERE url=?)", (url,))
        self.db.execute("DELETE FROM chunks WHERE url=?", (url,))

    def reload(self):
        """Refresh the in-memory vector matrix after a crawl batch."""
        rows = self.q("SELECT id, emb FROM chunks ORDER BY id")
        ids = np.array([r["id"] for r in rows], dtype=np.int64)
        matrix = np.frombuffer(b"".join(r["emb"] for r in rows), dtype=np.float32).reshape(len(rows), -1) if rows \
            else np.empty((0, 0), dtype=np.float32)
        with self.lock:
            self.ids, self.matrix = ids, matrix

    def vectors(self):
        with self.lock:
            return self.ids, self.matrix
