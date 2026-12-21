"""Build demo/: a local, clearly marked copy of the VJIT homepage for trying the chat button.

    python -m tools.make_demo

None of the website's own scripts are copied, forms do nothing, and links to its broken pages go to archived copies.
"""
import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup, Comment
from bs4.element import Stylesheet

from app.config import ROOT, SITE_URL
from app.crawler import UA, archive_link
from app.extract import HOSTS, is_pdf, looks_genuine

OUT = ROOT / "demo"
TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif", "image/svg+xml": ".svg", "image/x-icon": ".ico",
         "image/vnd.microsoft.icon": ".ico", "font/woff2": ".woff2", "font/woff": ".woff", "font/ttf": ".ttf", "application/font-woff": ".woff",
         "application/font-woff2": ".woff2", "application/x-font-ttf": ".ttf", "application/x-font-woff": ".woff"}
CSS_URL = re.compile(r"""url\(\s*(['"]?)(?!data:|#)([^'")]+)\1\s*\)""")
http = httpx.Client(headers={"User-Agent": UA}, timeout=60, follow_redirects=True)

BANNER = """<div style="position:relative;z-index:999999;background:#fff4d6;color:#614700;font:15px/1.5 system-ui,sans-serif;padding:9px 16px;text-align:center">
<strong>Demo copy</strong> for testing the chat button. This is not the official VJIT website: <a href="https://vjit.edu.in/" rel="noopener" style="color:#12407a;text-decoration:underline">vjit.edu.in</a></div>"""
STYLE = """<style>
html, body { overflow-x:clip; }
@media (max-width:980px) {
  .et-l--header .et_pb_section { padding:14px 0 !important; min-height:84px; }
  .et-l--header .et_pb_row { min-height:56px; background:url("DEMO_LOGO") right 16px center / 190px auto no-repeat; }
  .et-l--header .et_mobile_menu { width:min(300px, 80vw) !important; left:0; }
}
.et_animated, .et-waypoint, .et_pb_animation_top, .dsm-animated { opacity:1 !important; animation:none !important; }
.swiper-container, .swiper { overflow:hidden !important; }
.swiper-wrapper { display:flex !important; gap:16px; overflow-x:auto; scroll-snap-type:x mandatory; transform:none !important; height:auto !important; }
.swiper-slide { flex:0 0 auto; width:min(300px, 80vw) !important; height:auto !important; scroll-snap-align:start; opacity:1 !important; }
.et_pb_number_counter .percent p, .percent-value { white-space:nowrap; }
.et_pb_scroll_top, .swiper-button-prev, .swiper-button-next, .swiper-pagination { display:none !important; }
</style>"""
SCRIPT = """<script>
document.querySelectorAll("form").forEach(f => f.addEventListener("submit", e => { e.preventDefault(); alert("This is a demo copy. Nothing was sent."); }));
document.querySelectorAll(".et_pb_number_counter[data-number-value]").forEach(c => { c.style.opacity = 1; const v = c.querySelector(".percent-value"); if (v) v.textContent = Number(c.dataset.numberValue).toLocaleString("en-IN"); });
document.querySelectorAll(".mobile_menu_bar").forEach(b => b.addEventListener("click", () => { const m = b.closest(".et_mobile_nav_menu"); let l = m.querySelector(".et_mobile_menu");
  if (!l) { const src = b.closest(".et_pb_menu")?.querySelector(".et-menu"); if (!src) return; l = src.cloneNode(true); l.className = "et_mobile_menu"; l.removeAttribute("id"); m.append(l); l.style.display = "none"; }
  l.style.display = l.style.display === "none" ? "block" : "none"; }));
// Programme tabs
document.querySelectorAll(".dsm-advanced-tabs-container").forEach(box => { const tabs = [...box.querySelectorAll(".dsm-tab")], panels = [...box.querySelectorAll(".dsm-content-wrapper")];
  const pick = n => { [tabs, panels].forEach(list => list.forEach((x, i) => x.classList.toggle("dsm-active", i === n))); tabs.forEach((t, i) => t.setAttribute("aria-selected", i === n)); };
  tabs.forEach((t, i) => { t.addEventListener("click", () => pick(i)); t.addEventListener("keydown", e => { if (e.key === "Enter") pick(i); }); }); pick(0); });
// Photo panels open on hover
document.querySelectorAll(".dsm_image_accordion_child").forEach(c => { c.addEventListener("mouseenter", () => c.classList.add("dsm_image_accordion_active_item")); c.addEventListener("mouseleave", () => c.classList.remove("dsm_image_accordion_active_item")); });
// Simple slideshow for the top banner
document.querySelectorAll(".et_pb_slider").forEach(s => { const slides = [...s.querySelectorAll(":scope > .et_pb_slides > .et_pb_slide")]; if (!slides.length) return;
  let n = 0; const show = () => slides.forEach((x, i) => { x.style.display = i === n ? "block" : "none"; x.style.opacity = 1; }); show(); if (slides.length > 1) setInterval(() => { n = (n + 1) % slides.length; show(); }, 5000); });
document.querySelectorAll(".swiper-wrapper").forEach(w => setInterval(() => { if (w.matches(":hover")) return; w.scrollLeft + w.clientWidth >= w.scrollWidth - 5 ? w.scrollTo({left:0, behavior:"smooth"}) : w.scrollBy({left:316, behavior:"smooth"}); }, 4000));
</script>
<script src="/widget.js" defer></script>"""


def local(url):
    """Where a file from the college site will live in the demo, or None if it should not be copied."""
    p = urlparse(url)
    return hashlib.sha1(url.encode()).hexdigest()[:16] if p.scheme in ("http", "https") and p.hostname in HOSTS else None


def main():
    r = http.get(SITE_URL)
    r.raise_for_status()
    if not looks_genuine(r.text):
        raise SystemExit("The homepage does not look right, so nothing was copied.")
    soup = BeautifulSoup(r.text, "lxml")
    assets = {}

    def want(url, base=SITE_URL):
        if url.startswith("@@"):  # already handled
            return url
        full = urljoin(base, url.strip())
        if not local(full):
            return url
        assets[full] = None
        return f"@@{local(full)}@@"

    def css(text, base=SITE_URL):
        return CSS_URL.sub(lambda m: f'url("{want(m[2], base)}")', text)

    for t in soup(["script", "noscript", "iframe", "object", "embed", "base"]):
        t.decompose()
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for t in soup.select('[class*="wpsr-"], img[src*="facebook.com"], img.statcounter'):
        if not t.decomposed:
            t.decompose()
    for l in soup.find_all("link"):
        # The theme loads part of its design late, as rel="preload" switched on by a script.
        is_style = "stylesheet" in l.get("rel", []) or ("preload" in l.get("rel", []) and l.get("as") == "style")
        if is_style and local(urljoin(SITE_URL, l["href"])):
            full = urljoin(SITE_URL, l["href"])
            style = soup.new_tag("style")
            style.append(Stylesheet(css(http.get(full).raise_for_status().text, full)))
            l.replace_with(style)
        elif "icon" in l.get("rel", []):
            l["href"] = want(l["href"])
        else:
            l.decompose()
    for s in soup.find_all("style"):
        text = css("".join(s.strings))
        s.clear()
        s.append(Stylesheet(text))  # a plain string would be HTML-escaped, breaking "a > b" rules
    for m in soup.find_all("meta"):
        if not m.get("charset") and m.get("name") != "viewport":
            m.decompose()
    for t in soup.find_all(True):
        for a in [a for a in t.attrs if a.lower().startswith("on")]:
            del t[a]
        if "style" in t.attrs:
            t["style"] = css(t["style"])
    for i in soup.find_all("img"):
        src = i.get("data-src") or i.get("src") or ""
        for a in ("srcset", "sizes", "data-src", "data-srcset", "data-sizes", "data-lazyloaded"):
            i.attrs.pop(a, None)
        i["src"], i["loading"] = want(src), "lazy"
    for a in soup.find_all("a", href=True):
        full = urljoin(SITE_URL, a["href"].strip())
        host = urlparse(full).hostname
        if a["href"].startswith("#"):
            continue
        if full.split(":")[0] not in ("http", "https", "tel", "mailto"):
            del a["href"]
        elif host in HOSTS and full.rstrip("/") == SITE_URL.rstrip("/"):
            a["href"] = "./"
        else:
            a["href"] = archive_link(full) if host in HOSTS and not is_pdf(full) else full
            a["target"], a["rel"] = "_blank", "noopener noreferrer"
    for f in soup.find_all("form"):
        f.attrs = {k: v for k, v in f.attrs.items() if k in ("class", "id")}
    logo = next((i["src"] for i in soup.select("header img") if i["src"].startswith("@@")), "data:,")
    soup.title.string = "Demo copy - VJIT homepage with chat button"
    soup.head.append(BeautifulSoup('<meta name="robots" content="noindex,nofollow">' + STYLE.replace("DEMO_LOGO", logo), "html.parser"))
    soup.body.insert(0, BeautifulSoup(BANNER, "html.parser"))
    soup.body.append(BeautifulSoup(SCRIPT, "html.parser"))

    folder = OUT / "assets"
    folder.mkdir(parents=True, exist_ok=True)

    def fetch(url):
        have = next(folder.glob(local(url) + ".*"), None)
        if have:
            return url, have.name
        try:
            a = http.get(url)
            ext = TYPES.get(a.headers.get("content-type", "").split(";")[0].lower())
            if a.status_code != 200 or not ext:
                return url, None
            (folder / (local(url) + ext)).write_bytes(a.content)
            return url, local(url) + ext
        except httpx.HTTPError:
            return url, None

    with ThreadPoolExecutor(4) as pool:
        assets.update(pool.map(fetch, list(assets)))
    html = str(soup)
    for url, name in assets.items():
        html = html.replace(f"@@{local(url)}@@", f"assets/{name}" if name else "data:,")
    (OUT / "index.html").write_text(html, encoding="utf-8")
    missing = [u for u, n in assets.items() if not n]
    size = sum(f.stat().st_size for f in folder.iterdir()) / 1e6
    print(f"Demo written to {OUT}: {len(assets) - len(missing)} files, {size:.1f} MB; {len(missing)} unavailable")
    for u in missing:
        print("  missing", u)


if __name__ == "__main__":
    main()
