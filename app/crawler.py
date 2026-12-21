"""Keeps the knowledge base in step with vjit.edu.in.

The live site always wins. When its inner pages are broken (as found in December 2026: every
page but the homepage returns a 404), the newest Internet Archive copy is used and dated.
"""
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import quote, unquote

import httpx

from . import config, ocr
from .extract import canonical, chunk, clean, is_pdf, looks_genuine, parse_html, parse_pdf, table_requests, table_text

log = logging.getLogger("crawler")
HOME = config.SITE_URL
UA = "VJIT-Chatbot-Crawler/1.0"
CANARIES = [HOME + p for p in ("contact/", "cse/", "admissions/", "placements/", "library/")]
# Pages that change often: checked on every hourly run.
HOT = [HOME + p for p in (
    "examinations/notifications/", "examinations/timetables/", "academics/academic-calendar/", "placements/notifications/",
    "placements/statistics/", "admissions/", "online-fee-payment/", "contact/", "blog/", "category/events/",
    "category/achievements/", "category/placements/placement-drives/", "careers/")]
CORE = re.compile(r"^/(about-us|admissions|academics|placements|contact|infrastructure|leadership|library|examinations|"
                  r"online-fee-payment|departments|campus-life|research|cells|clubs|cse|cse-ds|cse-aiml|it|ece|eee|civil|mech|mba|hs)(/|$)")
PDF_SKIP = re.compile(r"aqar|naac|ssr|criterion|geo-?tag", re.I)
# Scans of individual people's feedback forms: not something a public chatbot should repeat.
# Built-in PDF text loses which column a date or amount belongs to; OCR keeps the table headings.
TABLES = re.compile(r"notice|notification|time-?table|calend[ae]r", re.I)
NO_OCR = re.compile(r"feedback", re.I)
PDF_KEY = re.compile(r"regulation|calend[ae]r|syllabus|fee|brochure|bus|hostel|admission|statistic|polic", re.I)
MAX_PDF_BYTES = 15_000_000


class Crawler:
    def __init__(self, store, embed):
        self.store, self.embed = store, embed
        self.busy = threading.Lock()
        self.stop = threading.Event()
        self.progress = ""
        self.http = httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True)

    # ---------- entry point ----------
    def refresh(self, full=False):
        """One refresh. Returns a summary dict, or None if a refresh is already running."""
        if not self.busy.acquire(blocking=False):
            return None
        stats = {"changed": 0, "unchanged": 0, "removed": 0, "failed": 0}
        started = time.time()
        try:
            was_healthy = self.store.get_meta("live_healthy") == "1"
            self.progress = "Checking the live website"
            self._live(HOME, stats)
            healthy = self._probe()
            self.store.set_meta("live_healthy", int(healthy))
            self.store.reload()
            full = full or (healthy and not was_healthy)
            if healthy:
                self._crawl_live(full, stats)
            elif full:
                log.warning("Live inner pages are broken; using Internet Archive copies")
                self._crawl_archive(stats)
            if full:
                self._crawl_pdfs(stats)
            self.store.reload()
            if not self.stop.is_set():
                now = time.time()
                self.store.set_meta("last_refresh", now)
                if full:
                    self.store.set_meta("last_full_refresh", now)
            log.info("%s refresh finished in %.0fs: %s", "Full" if full else "Quick", time.time() - started, stats)
            return stats
        finally:
            self.progress = ""
            self.busy.release()

    def _probe(self):
        ok = 0
        for u in CANARIES:
            try:
                r = self.http.get(u)
                ok += r.status_code == 200 and looks_genuine(r.text)
            except httpx.HTTPError:
                pass
        return ok >= 3

    # ---------- live site ----------
    def _live(self, url, stats):
        """Fetch one live page. Returns its links, or an empty set."""
        old = self.store.page(url)
        headers = {}
        if old and old["source"] == "live":
            if old["etag"]:
                headers["If-None-Match"] = old["etag"]
            if old["last_modified"]:
                headers["If-Modified-Since"] = old["last_modified"]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            r = self.http.get(url, headers=headers)
        except httpx.HTTPError as e:
            log.warning("%s: %s", url, e)
            stats["failed"] += 1
            return set()
        if r.status_code == 304:
            self.store.touch(url, today)
            stats["unchanged"] += 1
        elif r.status_code in (404, 410) and url != HOME:
            # Only reached while the live site is healthy, so the page is really gone.
            if old:
                self.store.delete_page(url)
                stats["removed"] += 1
            return set()
        elif r.status_code != 200 or not looks_genuine(r.text):
            stats["failed"] += 1
            return set()
        else:
            title, text, links = parse_html(r.text, url)
            for name, data_url in table_requests(r.text):
                try:
                    text += table_text(name, self.http.get(data_url).json())
                except (httpx.HTTPError, ValueError) as e:
                    log.warning("Table %r on %s: %s", name, url, type(e).__name__)
            self._save(url, title, "page", "live", today, text, links, stats, r)
            return links
        return {x["url"] for x in self.store.q("SELECT url FROM links WHERE src=?", (url,))}

    def _save(self, url, title, kind, source, captured, text, links, stats, r=None):
        h = r.headers if r is not None else {}
        changed = self.store.save_page(url, title, kind, source, captured, text, links, chunk, self.embed,
                                       h.get("etag"), h.get("last-modified"))
        stats["changed" if changed else "unchanged"] += 1

    def _crawl_live(self, full, stats):
        known = {r["url"] for r in self.store.q("SELECT url FROM pages WHERE kind='page'")}
        home_links = {r["url"] for r in self.store.q("SELECT url FROM links WHERE src=?", (HOME,))}
        queue = list(dict.fromkeys(HOT + sorted(u for u in home_links if full or u not in known)
                                   + (sorted(known) if full else [])))
        seen = {HOME}
        while queue and len(seen) < 3000 and not self.stop.is_set():
            url = queue.pop(0)
            if url in seen or is_pdf(url):
                continue
            seen.add(url)
            self.progress = f"Reading live page {len(seen)}"
            for link in self._live(url, stats):
                if link not in seen and (full or link not in known):
                    queue.append(link)
            if len(seen) % 25 == 0:
                self.store.reload()
            self.stop.wait(0.4)

    # ---------- Internet Archive ----------
    def _archive_index(self):
        rows = None
        for wait in (10, 20, 40, 0):  # this service often returns brief 503s
            try:
                r = self.http.get("https://web.archive.org/cdx/search/cdx", timeout=120, params={
                    "url": "vjit.edu.in", "matchType": "host", "output": "json", "fl": "original,timestamp",
                    "filter": ["statuscode:200", "mimetype:text/html"], "from": "2025"})
                r.raise_for_status()
                rows = r.json()[1:]
                self.store.set_meta("archive_index", json.dumps(rows))
                break
            except (httpx.HTTPError, ValueError) as e:
                log.warning("Archive index: %s", str(e).splitlines()[0][:80])
                if wait and self.stop.wait(wait):
                    break
        if rows is None:
            rows = json.loads(self.store.get_meta("archive_index", "null"))
            if rows is None:
                raise RuntimeError("The Internet Archive index is unavailable")
        newest = {}
        for original, ts in rows:
            u = canonical(original)
            if u and not is_pdf(u) and u != HOME and ts > newest.get(u, ("", ""))[0]:
                newest[u] = (ts, original)
        path = lambda u: u[len(HOME) - 1:]
        return sorted(newest.items(), key=lambda kv: (not CORE.match(path(kv[0])), path(kv[0]).count("/"), kv[0]))

    def _crawl_archive(self, stats):
        index = self._archive_index()  # on failure the scheduler retries soon
        todo = []
        for url, (ts, original) in index:
            old = self.store.page(url)
            day = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
            if old and old["captured"] and old["captured"] >= day:
                stats["unchanged"] += 1
            else:
                todo.append((url, ts, original, day))
        # Pages that fail go to a second pass, so one bad page never holds up the rest.
        for attempt in (1, 2):
            failed, done = [], 0
            with ThreadPoolExecutor(3) as pool:
                for i in range(0, len(todo), 3):
                    if self.stop.is_set():
                        return
                    batch = todo[i:i + 3]
                    self.progress = f"Reading archived page {i + 1} of {len(todo)}"
                    for item, r in zip(batch, pool.map(self._archive_get, batch)):
                        url, _, _, day = item
                        if r is None:
                            failed.append(item)
                        elif not looks_genuine(r.text):
                            stats["failed"] += 1
                        else:
                            title, text, links = parse_html(r.text, url)
                            self._save(url, title, "page", "archive", day, text, links, stats)
                        done += 1
                        if done % 24 == 0:
                            self.store.reload()
                    self.stop.wait(1.0)
            todo = failed
            if not todo:
                return
            log.info("Archive pass %d: %d pages failed", attempt, len(todo))
        stats["failed"] += len(todo)

    def _archive_get(self, item):
        url, ts, original, _ = item
        for retry in (True, False):
            wait = 3
            try:
                r = self.http.get(f"https://web.archive.org/web/{ts}id_/{original}", timeout=30)
                if r.status_code == 200:
                    return r
                reason = f"HTTP {r.status_code}"
                if r.status_code == 429:  # asked to slow down
                    after = r.headers.get("retry-after", "")
                    wait = min(int(after), 300) if after.isdigit() else 60
            except httpx.HTTPError as e:
                reason = type(e).__name__
            log.warning("Archive %s for %s", reason, url)
            if retry and self.stop.wait(wait):
                break
        return None

    # ---------- PDFs (served correctly by the live site) ----------
    def _crawl_pdfs(self, stats):
        urls = [r["url"] for r in self.store.q("SELECT DISTINCT url FROM links WHERE lower(url) LIKE '%.pdf'")]

        on_home = {r["url"] for r in self.store.q("SELECT url FROM links WHERE src=?", (HOME,))}

        def rank(u):
            m = re.search(r"/uploads/(\d{4})/(\d{2})/", u)
            stamp = int(m[1] + m[2]) if m else 0
            return (u not in on_home, not PDF_KEY.search(u), -stamp)

        urls.sort(key=rank)
        taken = 0
        for n, url in enumerate(urls, 1):
            if self.stop.is_set():
                return
            self.progress = f"Checking document {n} of {len(urls)}"
            m = re.search(r"/uploads/(\d{4})/", url)
            wanted = taken < config.MAX_PDFS and not PDF_SKIP.search(url) and (
                url in on_home or PDF_KEY.search(url) or (m and int(m[1]) >= datetime.now().year - 2))
            try:
                head = self.http.head(url)
                ok = head.status_code == 200 and "pdf" in head.headers.get("content-type", "")
                self.store.run("INSERT OR REPLACE INTO pdf_status VALUES(?,?,?)", (url, int(ok), time.time()))
                if ok and wanted:
                    taken += 1
                    self._pdf(url, head, stats)
                elif head.status_code in (404, 410) and self.store.page(url):
                    self.store.delete_page(url)
                    stats["removed"] += 1
            except httpx.HTTPError as e:
                log.warning("%s: %s", url, type(e).__name__)
                stats["failed"] += 1
            if n % 25 == 0:
                self.store.reload()
            self.stop.wait(0.2)

    def _pdf(self, url, head, stats):
        old = self.store.page(url)
        version = head.headers.get("last-modified") or ""
        has_text = old and self.store.q("SELECT 1 FROM chunks WHERE url=? LIMIT 1", (url,))
        finished = (has_text and not TABLES.search(url)) or NO_OCR.search(url) or self.store.get_meta(f"ocr:{url}") == version
        if old and old["last_modified"] and old["last_modified"] == version and finished:
            self.store.touch(url)
            stats["unchanged"] += 1
            return
        if int(head.headers.get("content-length") or 0) > MAX_PDF_BYTES:
            return
        r = self.http.get(url)
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            stats["failed"] += 1
            return
        try:
            text = parse_pdf(r.content)
        except Exception as e:  # pypdf raises many types on damaged files
            log.warning("Unreadable PDF %s: %s", url, type(e).__name__)
            text = ""
        scanned = len(text) <= 200
        if (scanned or TABLES.search(url)) and not NO_OCR.search(url):
            self.progress += " (reading a scan)"
            try:
                found = clean(ocr.read_pdf(r.content, config.OCR_MAX_PAGES))
                if scanned or len(found) > 0.6 * len(text):
                    text, scanned = found, True
            except Exception as e:  # a damaged scan must not stop the refresh
                log.warning("OCR failed for %s: %s: %s", url, type(e).__name__, e)
            self.store.set_meta(f"ocr:{url}", version)
        title = re.sub(r"[-_]+", " ", unquote(url.rsplit("/", 1)[1])[:-4]).strip() + (" (scanned PDF)" if scanned else " (PDF)")
        m = re.search(r"/uploads/(\d{4})/(\d{2})/", url)
        # Documents with no readable text are remembered, so they are not downloaded again.
        self._save(url, title, "pdf", "live", f"{m[1]}-{m[2]}" if m else None,
                   text if len(text) > (60 if scanned else 200) else "", set(), stats, r)


def archive_link(url, captured=None):
    """Link to the copy from that day, or the newest one."""
    return f"https://web.archive.org/web/{(captured or '2026').replace('-', '')}/" + quote(url, safe=":/%")
