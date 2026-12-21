"""Turn VJIT web pages and PDFs into clean text chunks. Nothing here touches disk."""
import io
import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, NavigableString
from pypdf import PdfReader

HOSTS = {"vjit.edu.in", "www.vjit.edu.in"}
SKIP_PATH = re.compile(
    r"^/(wp-json|wp-admin|wp-login|wp-includes|xmlrpc|comments|author|tag|feed)\b|/feed/?$|/page/\d+/?$|/embed/?$", re.I)
SOCIAL = re.compile(r"(facebook|instagram|twitter|x|linkedin|youtube|youtu|pinterest|statcounter|gstatic|googleapis)\.(com|be)$")
BLOCKS = ["p", "div", "section", "article", "ul", "ol", "table", "blockquote", "figure", "dl", "dt", "dd"]


def canonical(url, base="https://vjit.edu.in/"):
    """One spelling per page; None when the URL is not a crawlable VJIT page or PDF."""
    try:
        p = urlparse(urljoin(base, url.strip()))
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or (p.hostname or "") not in HOSTS:
        return None
    path = re.sub(r"/{2,}", "/", p.path or "/")
    if path.lower().endswith(".pdf"):
        return f"https://vjit.edu.in{path}"
    if p.query or SKIP_PATH.search(path) or re.search(r"\.[a-z0-9]{2,5}$", path, re.I) or "/wp-content/" in path:
        return None
    return f"https://vjit.edu.in{path.rstrip('/').lower()}/"


def is_pdf(url):
    return url.lower().endswith(".pdf")


def looks_genuine(html):
    """Reject error/parking/injected pages that are served in place of real content."""
    return "main-content" in html and "Vidya Jyothi" in html and "_skz_pid" not in html


def parse_html(html, url):
    """Return (title, text, links)."""
    soup = BeautifulSoup(html, "lxml")
    title = (soup.title.get_text(strip=True) if soup.title else "") or url
    title = re.sub(r"\s*[-|–]\s*Vidya Jyothi Institute of Technology\s*$", "", title)
    links = {c for a in soup.find_all("a", href=True) if (c := canonical(a["href"], url))}

    root = soup.select_one("#main-content") or soup.body or soup
    footer = soup.select_one("footer") if urlparse(url).path in ("", "/") else None
    parts = [root] + ([footer] if footer and root not in footer.parents else [])
    text = "\n".join(_render(p, url) for p in parts)
    return title, text, links


def _render(root, url):
    for t in root(["script", "style", "noscript", "form", "nav", "select", "input", "button", "iframe", "svg"]):
        t.decompose()
    for t in root.select('[class*="breadcrumb"]'):
        t.decompose()
    for img in root.find_all("img"):
        alt = (img.get("alt") or "").strip()
        img.replace_with(f" {alt} " if len(alt) > 3 and " " in alt and not re.search(r"\.\w{3,4}$", alt) else " ")
    for a in root.find_all("a", href=True):
        href = urljoin(url, a["href"].strip())
        host = urlparse(href).hostname or ""
        useful = is_pdf(href.split("?")[0]) or (
            href.startswith("http") and host not in HOSTS and not SOCIAL.search(host))
        if useful and a.get_text(strip=True):
            a.append(f" ({href})")
    for row in root.find_all("tr"):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])]
        row.replace_with(NavigableString("\n" + " | ".join(re.sub(r"\s+", " ", c) for c in cells) + "\n"))
    for br in root.find_all("br"):
        br.replace_with("\n")
    for h in root.find_all(re.compile(r"^h[1-6]$")):
        h.replace_with(NavigableString("\n## " + h.get_text(" ", strip=True) + "\n"))
    for li in root.find_all("li"):
        li.insert(0, NavigableString("\n- "))
        li.append(NavigableString("\n"))
    for b in root.find_all(BLOCKS):
        b.insert_before(NavigableString("\n"))
        b.insert_after(NavigableString("\n"))
    return clean(root.get_text())


JSON_STRING = r'("(?:[^"\\]|\\.)*")'


def table_requests(html):
    """Ninja Tables load their rows separately. Return [(table title, data URL)] on this site only."""
    found = []
    for m in re.finditer(r'"data_request_url":' + JSON_STRING, html):
        url = json.loads(m[1])
        if urlparse(url).hostname in HOSTS:
            titles = re.findall(r'"table_id":"?\d+"?,"title":' + JSON_STRING, html[:m.start()])
            found.append((json.loads(titles[-1]).removesuffix(".csv") if titles else "Table", url))
    return found


def table_text(title, rows):
    lines, header = [], None
    for row in rows if isinstance(rows, list) else []:
        row = row.get("value", row) if isinstance(row, dict) else None
        if not isinstance(row, dict):
            continue
        cells = {k: BeautifulSoup(str(v), "lxml").get_text(" ", strip=True) for k, v in row.items()
                 if not k.startswith("___") and isinstance(v, (str, int, float))}
        if header is None:
            header = list(cells)
            lines.append(" | ".join(header))
        lines.append(" | ".join(cells.get(k, "") for k in header))
    return f"\n## {title}\n" + "\n".join(lines) if lines else ""


def clean(text):
    out, seen = [], set()
    for line in text.replace("\xa0", " ").replace("\x00", "").splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if not re.search(r"\w", line) or re.fullmatch(r"(- )?(know|read|learn) more|download", line, re.I):
            continue
        # Sliders repeat whole sentences; table rows may repeat legitimately.
        if out and line == out[-1] or (len(line) > 40 and " | " not in line and line in seen):
            continue
        seen.add(line)
        out.append(line)
    return "\n".join(out)


def parse_pdf(data, max_pages=60):
    reader = PdfReader(io.BytesIO(data))
    return clean("\n".join((p.extract_text() or "") for p in reader.pages[:max_pages]))


def chunk(title, text, size=1100, overlap=150):
    """Split on line boundaries; every chunk carries its page title and current heading."""
    chunks, buf, heading = [], "", ""

    def flush():
        body = buf.strip()
        if len(re.sub(r"^## .*$", "", body, flags=re.M).strip()) > 20 or (body and not chunks):
            head = title if not heading or heading in body else f"{title} — {heading}"
            chunks.append(f"{head}\n{body}")

    start_heading = ""
    for line in text.splitlines():
        pieces = [line[i:i + size] for i in range(0, len(line), size)]
        for piece in pieces:
            if piece.startswith("## "):
                start_heading = piece[3:]
                if len(buf) > size * 0.6:
                    flush()
                    buf = ""
            if buf and len(buf) + len(piece) > size:
                flush()
                tail = buf[-overlap:]
                buf = tail[tail.find("\n") + 1:] if "\n" in tail else ""
            if not buf:
                heading = start_heading
            buf += piece + "\n"
    flush()
    return chunks
