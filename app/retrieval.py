"""Hybrid search: vectors + keywords, then a cross-encoder reranker."""
import re
import threading
from datetime import date

import numpy as np
from sentence_transformers import CrossEncoder, SentenceTransformer

from . import config, timetables

SHORTLIST = 12  # passages reranked per search; the slow step on a CPU
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
STOP = set("a an the is are was were of in on at to for and or do does did what which who whom how when where why can i me my we "
           "you your it its be with about tell please give there any from this that vjit college".split())


OFFICIAL = re.compile(
    r"^https://vjit\.edu\.in/($|(about-us|admissions|academics|placements|contact|infrastructure|leadership|library|examinations|"
    r"online-fee-payment|departments|campus-life|research|cells|clubs|cse|cse-ds|cse-aiml|it|ece|eee|civil|mech|mba|hs)/)")
DOCUMENT_WORDS = re.compile(r"regulation|syllabus|\br-?\d\d\b|attendance|credit|calendar|timetable|polic|pdf|bus|brochure|rule|\bfees?\b|tuition|notice|notification|\bexams?\b|examination|vacation|holiday|semester|\bmid\b", re.I)


# The homepage carries the news feed and the list of programmes, and is the page most often up to date.
# Pages that hold a topic's year-by-year figures; a question on the topic always gets them.
TOPIC_PAGES = [
    (re.compile(r"\b(placements?|placed|packages?|salary|salaries|lpa|recruit\w*|offers?)\b", re.I), "placements/fast-facts/"),
    (re.compile(r"\b(rank\w*|nirf|outlook|the week|accredit\w*|grad(e|ing)|top college|best college)\b", re.I), "about-us/ranking-and-awards/"),
    # Notices posted as a new PDF each time: a "%" path pins the newest few files whose address matches it.
    (re.compile(r"\b(re-?valuation|re-?counting|rc\s*/?\s*rv)\b", re.I), "wp-content/uploads/%rc-rv-notification%.pdf"),
    # ...and the rule that says when one may apply, from the newest regulations: only the passage that states it.
    (re.compile(r"\b(re-?valuation|re-?counting|rc\s*/?\s*rv)\b", re.I), "wp-content/uploads/%regulations%.pdf", "%recounting/revaluation%", 1),
]
NEWEST_NOTICES = 3
HOMEPAGE_WORDS = re.compile(r"\b(latest|recent(ly)?|news|new|upcoming|current|today|now|happening|announcements?|"
                            r"branch(es)?|courses?|programs?|programmes?|degrees?)\b", re.I)


def named_document(url, query):
    """How well a PDF's file name matches a regulation named in the question, such as "B.Tech R-25" (0 to 2)."""
    flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    codes = [flat(c) for c in re.findall(r"\br[- ]?\d\d\b", query, re.I)]
    name = flat(url.rsplit("/", 1)[-1])
    if not any(c in name for c in codes):
        return 0
    asked = [p for p in ("btech", "mtech", "mba") if p in flat(query)] or ["btech"]  # most students are B.Tech
    return 1 + any(p in name for p in asked)


def year_shell(text):
    """A page part that is a list of year labels ("2021-2025", "2020-24") with almost nothing else: its tables were never saved."""
    lines = [l.strip() for l in text.splitlines()[1:] if l.strip()]
    years = [l for l in lines if re.fullmatch(r"[\d\s/–-]+", l) and re.search(r"(19|20)\d\d", l)]
    rest = " ".join(l for l in lines if l not in years and not l.startswith("#"))
    return len(years) >= 3 and len(rest) < 40


def prior(url, kind, captured, query, front=False):
    """Reranker bonus: official, current pages beat old PDFs and event reports that merely mention the same words."""
    bonus = 0.0
    if kind == "page" and OFFICIAL.match(url):
        bonus += 2.0 if url.count("/") <= 4 else 1.0  # homepage and top-level sections first
    if kind == "pdf" and front:  # linked from the homepage: a current official notice
        bonus += 3.0
    elif kind == "pdf" and not DOCUMENT_WORDS.search(query):
        bonus -= 3.0
    bonus += 3.0 * named_document(url, query)
    if captured:
        year, month = int(captured[:4]), int(captured[5:7])
        today = date.today()
        bonus -= 0.8 * min(max(today.year - year + (today.month - month) / 12, 0), 5)
    return bonus


def _load(cls, name, **kw):
    try:
        return cls(name, device="cpu", local_files_only=True, **kw)
    except Exception:  # first run on this machine: download it
        return cls(name, device="cpu", **kw)


SHORT_PAGE = 4500  # characters


class Retriever:
    def __init__(self, store):
        self.store = store
        self.encoder = _load(SentenceTransformer, config.EMBEDDING_MODEL)
        self.reranker = _load(CrossEncoder, config.RERANK_MODEL, max_length=512)
        self.lock = threading.Lock()

    def embed(self, texts):
        out = []
        for i in range(0, len(texts), 16):  # release the lock between batches so chats stay responsive
            with self.lock:
                out.extend(self.encoder.encode(texts[i:i + 16], normalize_embeddings=True, show_progress_bar=False))
        return out

    def search(self, query):
        """Return (confidence, passages). Passages include neighbouring chunks of the same page."""
        query = re.sub(r"\b(20)(\d\d)\s?[-–/]\s?(\d\d)\b(?![-./]?\d)",  # the website writes 2024-25 as 2024-2025
                       lambda m: f"{m[0]} {m[1]}{m[2]}-{m[1]}{m[3]}" if int(m[3]) == int(m[2]) + 1 else m[0], query)
        ids, matrix = self.store.vectors()
        if not len(ids):
            return 0.0, []
        vec = self.embed([QUERY_PREFIX + query])[0]
        scores = matrix @ vec
        best = np.argsort(-scores)[:config.TOP_K * 3]
        confidence = float(scores[best[0]])
        picked = [int(ids[i]) for i in best]
        # Thousands of PDF passages can crowd out the website itself, so pages get their own places.
        pages = {r[0] for r in self.store.q("SELECT c.id FROM chunks c JOIN pages p ON p.url=c.url WHERE p.kind='page'")}
        is_page = np.array([int(i) in pages for i in ids])
        picked += [int(ids[i]) for i in np.argsort(-np.where(is_page, scores, -1))[:config.TOP_K * 3]]
        by_meaning, by_words = list(dict.fromkeys(picked)), []
        words = [w for w in re.findall(r"\w+", query.lower()) if w not in STOP]
        if words:
            match = " OR ".join(f'"{w}"' for w in words)
            by_words = [r[0] for r in self.store.q(
                "SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?", (match, config.TOP_K * 3))]
            picked += by_words
        named = {r["url"] for r in self.store.q("SELECT url FROM pages WHERE kind='pdf'") if named_document(r["url"], query)}
        if named:
            inside = {r["id"] for r in self.store.q("SELECT id, url FROM chunks") if r["url"] in named}
            mask = np.array([int(i) in inside for i in ids])
            picked = [int(ids[i]) for i in np.argsort(-np.where(mask, scores, -1))[:config.TOP_K * 3] if mask[i]] + picked
        # Notices linked from the homepage: their opening says what they are about, so it is always a candidate.
        front = {r["url"] for r in self.store.q(
            "SELECT l.url FROM links l JOIN pages p ON p.url=l.url WHERE l.src=? AND p.kind='pdf'", (config.SITE_URL,))}
        opening = {r["id"] for u in front for r in self.store.q("SELECT id FROM chunks WHERE url=? AND ord<2", (u,))}
        if DOCUMENT_WORDS.search(query):
            picked += sorted(opening)
        sheets = {}
        if timetables.ABOUT_EXAMS.search(query):
            sheets = {r["url"]: n for r in self.store.q("SELECT url FROM pages WHERE kind='pdf'")
                      if (n := timetables.score(r["url"], query)) >= 2}
            sheets = dict(sorted(sheets.items(), key=lambda kv: -kv[1])[:4])
            picked += [r["id"] for u in sheets for r in self.store.q("SELECT id FROM chunks WHERE url=? AND ord=0", (u,))]
        topics, rule_ids = set(), set()
        for words, path, *rule in TOPIC_PAGES:
            if not words.search(query):
                continue
            # A rule: only the passages that contain it (spaces ignored, as PDFs split words), from the newest n files.
            text, limit = rule or ("%", NEWEST_NOTICES)
            if "%" in path:  # upload folders are named by year and month, so the address sorts newest last
                urls = [r["url"] for r in self.store.q(
                    "SELECT DISTINCT c.url FROM chunks c WHERE c.url LIKE ? AND replace(c.text,' ','') LIKE ? ORDER BY c.url DESC LIMIT ?",
                    (config.SITE_URL + path, text, limit))]
            else:
                urls = [config.SITE_URL + path]
            for url in urls:
                topics.add(url)
                sheets[url] = max(sheets.get(url, 0), 1)
                found = [r["id"] for r in self.store.q("SELECT id FROM chunks WHERE url=? AND replace(text,' ','') LIKE ?",
                                                       (url, text))]
                picked += found
                if rule:
                    rule_ids.update(found)
        bonus = lambda r: (prior(r["url"], r["kind"], r["captured"], query, r["url"] in front) + 2.0 * sheets.get(r["url"], 0)
                           - 3.0 * (r["kind"] == "page" and year_shell(r["text"])))
        picked = list(dict.fromkeys(picked))
        marks = ",".join("?" * len(picked))
        rows = self.store.q(f"""SELECT c.id, c.url, c.ord, c.text, p.title, p.kind, p.source, p.captured
                                FROM chunks c JOIN pages p ON p.url=c.url WHERE c.id IN ({marks})""", picked)
        if not rows:
            return 0.0, []
        # Reranking is the slow step, so only the most promising candidates go through it.
        # Hybrid ranking: a passage ranked high by both meaning and keywords beats one found by only one of them.
        fused = {}
        for ranking in (by_meaning, by_words):
            for place, c in enumerate(ranking):
                fused[c] = fused.get(c, 0) + 1 / (60 + place)
        score_of = dict(zip(ids.tolist(), scores.tolist()))
        rows.sort(key=lambda r: -(score_of.get(r["id"], 0) + 0.05 * bonus(r) + 3 * fused.get(r["id"], 0)))
        rows = rows[:SHORTLIST] + [r for r in rows[SHORTLIST:] if r["url"] in topics]  # a topic page always gets a fair look
        with self.lock:
            rank = self.reranker.predict([(query, r["text"]) for r in rows], show_progress_bar=False)
        rank = [float(x) + bonus(r) for x, r in zip(rank, rows)]
        ordered = [rows[i] for i in np.argsort(-np.asarray(rank))]
        # The reranker scores long lists ("- Outlook-2025: 82th Rank") poorly; a topic page is the authority, so it always comes first.
        first = {}
        # A rule's own passage stands for its file: another passage of the same file may not state the rule at all.
        for r in sorted(ordered, key=lambda r: r["id"] not in rule_ids):
            if r["url"] in topics and r["url"] not in first:
                first[r["url"]] = r
        first = {r["url"]: r for r in ordered if r in first.values()}  # back in ranked order
        ordered = list(first.values()) + [r for r in ordered if r not in first.values()]

        passages, used, by_url = [], set(), {}
        if HOMEPAGE_WORDS.search(query) and (home := self.store.page(config.SITE_URL)):
            parts = self.store.q("SELECT ord, text FROM chunks WHERE url=? ORDER BY ord LIMIT 8", (home["url"],))
            used.update((home["url"], n["ord"]) for n in parts)
            by_url[home["url"]] = {**{k: home[k] for k in ("url", "title", "kind", "source", "captured")},
                                   "text": "\n".join(n["text"] for n in parts)}
            passages.append(by_url[home["url"]])
        for r in ordered[:config.TOP_K]:
            # The best RERANK_TOP_K hits also bring their neighbours for context.
            span = 1 if len(passages) < config.RERANK_TOP_K else 0
            near = self.store.q("SELECT ord, text FROM chunks WHERE url=? AND ord BETWEEN ? AND ? ORDER BY ord",
                                (r["url"], r["ord"] - span, r["ord"] + span))
            if timetables.IS_TIMETABLE.search(r["url"]) and r["kind"] == "pdf":
                if r["url"] in by_url:
                    continue
                # A timetable only makes sense whole: every branch is a separate row.
                near = self.store.q("SELECT ord, text FROM chunks WHERE url=? AND ord<10 ORDER BY ord", (r["url"],))
            elif r["kind"] == "page" and r["url"] not in by_url and (whole := self.store.q(
                    "SELECT ord, text FROM chunks WHERE url=? ORDER BY ord", (r["url"],))) and sum(len(n["text"]) for n in whole) <= SHORT_PAGE:
                near = whole  # a short page comes whole, so a list of years is never cut in half
            elif r["url"] in front and r["url"] not in by_url:
                have = {n["ord"] for n in near}
                near = [n for n in self.store.q("SELECT ord, text FROM chunks WHERE url=? AND ord<2 ORDER BY ord", (r["url"],))
                        if n["ord"] not in have] + near
            fresh = [n for n in near if (r["url"], n["ord"]) not in used]
            if not any(n["ord"] == r["ord"] for n in fresh):
                continue
            used.update((r["url"], n["ord"]) for n in fresh)
            text = "\n".join(n["text"] for n in fresh)
            if r["url"] in by_url:  # one numbered source per page
                by_url[r["url"]]["text"] += "\n" + text
                continue
            passages.append({"url": r["url"], "title": r["title"], "kind": r["kind"], "source": r["source"],
                             "captured": r["captured"], "text": text})
            by_url[r["url"]] = passages[-1]
        return confidence, passages
