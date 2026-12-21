import json
import numpy as np
import pytest

from app import crawler as crawler_mod
from app.crawler import Crawler
from app.extract import canonical, chunk, looks_genuine, parse_html, table_requests, table_text
from app.store import Store

SITE = "https://vjit.edu.in/"
INJECTED = '<html><head><script>var _skz_pid = "X";</script></head><body></body></html>'


def page(body, title="Hostel"):
    return (f"<html><title>{title} - Vidya Jyothi Institute of Technology</title>"
            f"<div id='main-content'>{body}</div></html>")


def embed(texts):
    embed.calls += len(texts)
    return [np.ones(4, dtype=np.float32) / 2 for _ in texts]


embed.calls = 0


@pytest.fixture
def store(tmp_path):
    embed.calls = 0
    return Store(tmp_path / "t.db")


def save(store, url, text, source="live", captured="2026-12-01"):
    return store.save_page(url, "T", "page", source, captured, text, set(), chunk, embed)


@pytest.mark.parametrize("raw,want", [
    ("https://www.vjit.edu.in/CSE", SITE + "cse/"),
    ("/contact/#map", SITE + "contact/"),
    ("http://vjit.edu.in/wp-content/uploads/2025/10/A.pdf?x=1", SITE + "wp-content/uploads/2025/10/A.pdf"),
    ("https://vjit.edu.in/blog/page/2/", None), ("/wp-json/", None), ("/?p=3", None),
    ("https://evil.example/vjit.edu.in/", None), ("tel:+91", None), ("/a.jpg", None)])
def test_canonical(raw, want):
    assert canonical(raw) == want


def test_parse_keeps_tables_lists_and_pdf_links():
    title, text, links = parse_html(page(
        "<h2>Fees</h2><table><tr><th>Room</th><th>Fee</th></tr><tr><td>AC</td><td>90000</td></tr></table>"
        "<ul><li>Wifi</li></ul><a href='/wp-content/uploads/2025/01/bus.pdf'>Bus</a><script>bad()</script>"
        "<form>Your Name</form>"), SITE + "hostel/")
    assert title == "Hostel"
    assert "## Fees" in text and "AC | 90000" in text and "- Wifi" in text
    assert f"Bus ({SITE}wp-content/uploads/2025/01/bus.pdf)" in text
    assert "bad()" not in text and "Your Name" not in text
    assert SITE + "wp-content/uploads/2025/01/bus.pdf" in links


def test_injected_page_is_rejected():
    assert not looks_genuine(INJECTED)
    assert not looks_genuine(page("x") + INJECTED)
    assert looks_genuine(page("x"))


def test_chunks_are_bounded_and_complete():
    text = "\n".join(f"## H{i}\nfact number {i} " + "word " * 60 for i in range(30))
    parts = chunk("Title", text)
    assert all(len(p) < 1400 for p in parts) and all(p.startswith("Title") for p in parts)
    assert all(any(f"fact number {i} " in p for p in parts) for i in range(30))


def test_store_update_only_embeds_changes(store):
    assert save(store, "u", "hello world of hostels and buses")
    assert embed.calls == 1
    assert not save(store, "u", "hello world of hostels and buses")
    assert embed.calls == 1
    assert save(store, "u", "brand new text about the library")
    assert store.q("SELECT count(*) FROM chunks")[0][0] == store.q("SELECT count(*) FROM fts")[0][0] == 1
    assert not store.q("SELECT rowid FROM fts WHERE fts MATCH 'hostels'")


class FakeResponse:
    def __init__(self, status, text=""):
        self.status_code, self.text, self.headers, self.content = status, text, {}, text.encode()


def make(store, monkeypatch, respond):
    c = Crawler(store, embed)
    c.http = type("H", (), {"get": lambda self, u, **k: respond(u), "head": lambda self, u, **k: respond(u)})()
    monkeypatch.setattr(c.stop, "wait", lambda *_: False)
    return c


def test_broken_live_site_never_erases_knowledge(store, monkeypatch):
    save(store, SITE + "contact/", "Phone number of the college office is here", source="archive")
    c = make(store, monkeypatch, lambda u: FakeResponse(200, page("home text")) if u == SITE else FakeResponse(404, INJECTED))
    monkeypatch.setattr(c, "_archive_index", lambda: [])
    c.refresh(full=True)
    assert store.page(SITE + "contact/") and store.get_meta("live_healthy") == "0"


def test_recovered_site_replaces_archive_and_drops_removed_pages(store, monkeypatch):
    save(store, SITE + "contact/", "Old archived phone number from last year", source="archive")
    save(store, SITE + "gone/", "A page that was removed from the website", source="archive")
    c = make(store, monkeypatch, lambda u: FakeResponse(404) if "gone" in u else FakeResponse(200, page(f"new text for {u}")))
    stats = c.refresh()  # an hourly run notices the recovery and upgrades itself to a full one
    assert store.page(SITE + "contact/")["source"] == "live"
    assert store.page(SITE + "gone/") is None and stats["removed"] >= 1
    assert store.get_meta("last_full_refresh")


def test_archive_skips_pages_already_current(store, monkeypatch):
    fetched = []

    def respond(u):
        if "web.archive.org" in u:
            fetched.append(u)
            return FakeResponse(200, page("archived text about the hostel"))
        return FakeResponse(200, page("home")) if u == SITE else FakeResponse(404)
    c = make(store, monkeypatch, respond)
    monkeypatch.setattr(c, "_archive_index", lambda: [(SITE + "hostel/", ("20251028093918", SITE + "hostel/"))])
    c.refresh(full=True)
    c.refresh(full=True)
    assert len(fetched) == 1 and store.page(SITE + "hostel/")["captured"] == "2025-10-28"


def test_archive_link():
    assert "/web/20251028/" in crawler_mod.archive_link(SITE, "2025-10-28")
    assert crawler_mod.archive_link(SITE + "cse/") == "https://web.archive.org/web/2026/https://vjit.edu.in/cse/"


def test_plugin_tables_are_read():
    html = ('<script>x={"table_id":"7","title":"Placements - 2024-25.csv","columns":[]};'
            'y={"data_request_url":"https:\\/\\/vjit.edu.in\\/wp-admin\\/admin-ajax.php?table_id=7"};'
            'z={"data_request_url":"https:\\/\\/evil.example\\/x"}</script>')
    assert table_requests(html) == [("Placements - 2024-25", "https://vjit.edu.in/wp-admin/admin-ajax.php?table_id=7")]
    text = table_text("P", [{"value": {"company": "<b>ADP</b>", "offers": 12}}, {"value": {"company": "TCS", "offers": 40}}])
    assert text == "\n## P\ncompany | offers\nADP | 12\nTCS | 40"


def test_failed_archive_page_is_retried_without_blocking_others(store, monkeypatch):
    calls = []

    def respond(u):
        if "web.archive.org" in u:
            calls.append(u)
            if u.endswith("/a/") and sum(c.endswith("/a/") for c in calls) < 3:
                return FakeResponse(503)
            return FakeResponse(200, page(f"archived text for {u}"))
        return FakeResponse(200, page("home")) if u == SITE else FakeResponse(404)
    c = make(store, monkeypatch, respond)
    monkeypatch.setattr(c, "_archive_index", lambda: [(SITE + x, ("20251028093918", SITE + x)) for x in ("a/", "b/", "c/", "d/")])
    assert c.refresh(full=True)["failed"] == 0
    assert store.page(SITE + "a/") and store.page(SITE + "d/")
    assert calls[-1].endswith("/a/")


def test_archive_index_falls_back_to_last_good_copy(store, monkeypatch):
    c = make(store, monkeypatch, lambda u: FakeResponse(503))
    monkeypatch.setattr(FakeResponse, "raise_for_status", lambda self: (_ for _ in ()).throw(ValueError("503")), raising=False)
    with pytest.raises(RuntimeError):
        c._archive_index()
    store.set_meta("archive_index", '[["https://vjit.edu.in/cse/", "20251030105209"]]')
    assert c._archive_index() == [(SITE + "cse/", ("20251030105209", SITE + "cse/"))]


def test_scanned_table_keeps_headings_and_merged_cells():
    import cv2
    from app import ocr
    img = np.full((400, 800, 3), 255, np.uint8)
    for x in (50, 250, 500, 750):
        cv2.line(img, (x, 50), (x, 350), (0, 0, 0), 2)
    for y, x1 in ((50, 750), (150, 750), (250, 500), (350, 750)):  # the last column is merged over both rows
        cv2.line(img, (50, y), (x1, y), (0, 0, 0), 2)
    item = lambda x, y, t: (x, y, x + 80, y + 20, t, 0.99, True)
    text = ocr.page_text(img, [item(100, 10, "TIME TABLE"), item(100, 90, "BRANCH"), item(300, 90, "17.06"), item(560, 90, "19.06"),
                               item(100, 190, "CIVIL"), item(300, 190, "Steel"), item(100, 290, "CSE"), item(560, 240, "Ethics")])
    assert text.splitlines() == ["TIME TABLE", "BRANCH | 17.06 | 19.06", "CIVIL | 17.06: Steel | 19.06: Ethics", "CSE | 19.06: Ethics"]


def test_scan_is_read_once_and_feedback_forms_never(store, monkeypatch):
    read = []
    monkeypatch.setattr(crawler_mod, "parse_pdf", lambda data: "")
    monkeypatch.setattr(crawler_mod.ocr, "read_pdf", lambda data, n: read.append(1) or "Exam fee is Rs.1450 for the whole semester " * 3)
    r = FakeResponse(200, "%PDF")
    r.headers = {"last-modified": "Mon"}
    c = make(store, monkeypatch, lambda u: r)
    stats = {"changed": 0, "unchanged": 0, "failed": 0, "removed": 0}
    for url in (SITE + "fee.pdf", SITE + "fee.pdf", SITE + "feedback_students.pdf"):
        c._pdf(url, r, stats)
    assert len(read) == 1 and "scanned PDF" in store.page(SITE + "fee.pdf")["title"]
    assert not store.q("SELECT 1 FROM chunks WHERE url LIKE '%feedback%'")


def test_notice_with_flattened_text_is_read_again_by_ocr(store, monkeypatch):
    monkeypatch.setattr(crawler_mod, "parse_pdf", lambda data: "95,200 1,15,000 19,800 " * 12)
    monkeypatch.setattr(crawler_mod.ocr, "read_pdf", lambda data, n: "\n".join(f"Row {i} | Fee now: 1,15,000 | Balance: 19,800" for i in range(9)))
    r = FakeResponse(200, "%PDF")
    r.headers = {"last-modified": "Mon"}
    c = make(store, monkeypatch, lambda u: r)
    stats = {"changed": 0, "unchanged": 0, "failed": 0, "removed": 0}
    c._pdf(SITE + "notice.pdf", r, stats)
    c._pdf(SITE + "brochure.pdf", r, stats)
    assert "Balance: 19,800" in store.q("SELECT text FROM chunks WHERE url LIKE '%notice%'")[0][0]
    assert "Balance" not in store.q("SELECT text FROM chunks WHERE url LIKE '%brochure%'")[0][0]


@pytest.mark.parametrize("question,want", [
    ("II B.Tech II semester regular exams June 2025 timetable for ECE", "time-table-ii-iir22-regular-exams-june-25.pdf"),
    ("3rd year 2nd sem CSE exam timetable June 2025", "time-table-iii-iir22-regular-exams-june-25.pdf"),
    ("MBA first semester supplementary exam dates August 2025", "time-table-mba-i-sem-supply-aug-sep-25.pdf"),
    ("MBA R19 II sem supply timetable", "time-table-mbar19-ii-sem-supply-exam-aug-2025.pdf"),
    ("IV year mid-1 exam timetable September 2025", "time-table-iv-ir22-mid-i-sep-2025.pdf"),
    ("M.Tech R23 second semester mid 2 timetable", "time-table-m.techr23-ii-sem-mid-ii-aug-2025.pdf")])
def test_timetable_is_matched_by_name(question, want):
    from app.timetables import score
    files = ["time-table-i-iir22-mid-ii-june-july-25.pdf", "time-table-ii-iir22-regular-exams-june-25.pdf",
             "time-table-iii-iir22-regular-exams-june-25.pdf", "time-table-m.tech_.-i-sem-supply-aug-sep-25.pdf",
             "time-table-m.techr23-ii-sem-mid-ii-aug-2025.pdf", "time-table-m.techr23-ii-sem-regular-supply-exam-aug-2025.pdf",
             "time-table-mba-i-sem-supply-aug-sep-25.pdf", "time-table-mbar19-ii-sem-supply-exam-aug-2025.pdf",
             "time-table-mbar22-ii-sem-mid-ii-aug-2025.pdf", "time-table-iii-ir22-mid-i-sep-2025.pdf", "time-table-iv-ir22-mid-i-sep-2025.pdf"]
    assert max(files, key=lambda f: score(SITE + f, question)) == want


def test_timetable_matching_ignores_other_questions():
    from app.timetables import describe, score
    assert score(SITE + "time-table-iii-ir22-mid-i-sep-2025.pdf", "What is the hostel fee?") == 0
    assert describe("what should I do before the exam")["numerals"] == []


SOURCE = """[1] Time table (scanned PDF uploaded 2025-08)
BRANCH | 01.09.2025 FN (MONDAY) | AN: 01:30 PM TO 03:30 PM
Tuition fee Rs.1,15,000/- for 2026-2027, balance 19,800/-. Dr. A. Srujana, Principal, principal@vjit.ac.in +91 73 73 637 637
https://vjit.edu.in/a.pdf Library has 55,385 volumes. Package 9.6 LPA"""


@pytest.mark.parametrize("line", [
    "The fee is **₹1,15,000** and the balance is ₹19800 [1].", "Exam on 1 September 2025 (Monday), 1:30 PM - 3:30 PM",
    "| 01.09.2025 | Maths |", "Principal: Dr. A. Srujana (principal@vjit.ac.in)", "Call +91 7373637637 or see https://vjit.edu.in/a.pdf.",
    "It has 55,385 volumes", "2. There are 8 branches", "Uploaded in August 2025", "₹9.6 LPA", "For the year 2026-27"])
def test_supported_facts_pass(line):
    from app.grounding import Sources
    assert Sources(SOURCE).problems(line) == []


@pytest.mark.parametrize("line", [
    "The fee is ₹1,25,000", "Exam on 2 September 2025", "Uploaded in March 2025", "Dr. K. Padmaja is the principal", "Mail info@vjit.ac.in",
    "See https://vjit.edu.in/b.pdf", "Call +91 98 48 012 345", "It has 60,000 volumes", "Highest package ₹8 LPA", "95% attendance"])
def test_invented_facts_are_caught(line):
    from app.grounding import Sources, prune
    assert Sources(SOURCE).problems(line)
    assert prune(f"Fine [1].\n{line}", Sources(SOURCE)) == "Fine [1]."


def _chat(monkeypatch, replies, context="[1] Fees (live page)\nTuition fee Rs.1,15,000"):
    import asyncio
    from app import llm, main
    calls = iter(replies)

    async def stream(messages, *a, **k):
        yield next(calls)
    monkeypatch.setattr(llm, "stream", stream)
    return asyncio.run(main.grounded_answer([], context, "What is the tuition fee?"))


def test_invented_number_never_reaches_the_user(monkeypatch):
    text, how = _chat(monkeypatch, ["The fee is ₹1,15,000 [1].\nHostel is ₹90,000.", "OK", "NONE"])
    assert text == "The fee is ₹1,15,000 [1]." and how == "corrected"


def test_answer_with_no_source_is_refused(monkeypatch):
    assert "could not find" in _chat(monkeypatch, [], context="")[0]
    assert "could not find" in _chat(monkeypatch, ["It is ₹99,999.", "1. wrong", "1| It is ₹99,999."])[0]


def test_options_of_different_rows_are_not_mixed():
    from app.grounding import Sources
    s = Sources("CIVIL | 04.09.2025 AN: EVHV/ESS/ BAE/WD/FCS/FE\nCSE | 04.09.2025 AN: RS&GIS/IEE/SWM/EVHV ESS/BAE/IoT-RTA/FE")
    assert s.problems("| Elective | RS&GIS / IEE / SWM / EVHV / ESS / BAE / IoT\u2011RTA / FE |") == []
    assert s.problems("| Elective | RS&GIS / IEE / SWM / EVHV / ESS / BAE / IoT-RTA / WD / FCS / FE |")


def test_guesses_are_caught():
    from app.grounding import Sources
    assert Sources(SOURCE).problems("This usually indicates different sections.")
    assert Sources("Classes usually start at 9").problems("Classes usually start at 9") == []


def test_outside_advice_is_caught():
    from app.grounding import Sources
    assert Sources(SOURCE).problems("Please check the TS-EAMCET counselling website.")
    assert Sources(SOURCE).problems("Please call the college on +91 73 73 637 637.") == []


def test_highest_needs_the_website_to_say_so():
    from app.grounding import Sources
    s = Sources("Quick Facts 2025\n20 LPA offered by Vivnovation\n" + "x " * 200 + "\n12 students with 12 LPA, the highest package for the year")
    assert s.problems("The highest package in 2024-25 was 20 LPA by Vivnovation.")
    assert s.problems("The highest package was 12 LPA.") == []
    assert s.problems("Vivnovation offered 20 LPA.") == []


def test_only_faulty_lines_are_edited():
    from app.grounding import apply_edits
    assert apply_edits("a\nb\nc\nd", "2| B\n3| DELETE") == "a\nB\nd"
    assert apply_edits("a\nb", "NONE") == "a\nb"


def test_checked_answer_is_reused_until_the_website_changes(store, monkeypatch):
    import asyncio
    from app import main
    made = []

    async def grounded(*a):
        made.append(1)
        return "Fee is listed [1].", "answered"
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "grounded_answer", grounded)
    monkeypatch.setattr(main, "analytics", lambda *a: None)
    monkeypatch.setattr(main, "retriever", type("R", (), {"search": lambda self, q: (0.9, [])})())
    main.checked.clear()

    async def ask(text):
        return "".join([e async for e in main.answer(main.ChatIn(message=text))])
    assert "Fee is listed" in asyncio.run(ask("What is the fee?")) and "Fee is listed" in asyncio.run(ask("what is the FEE"))
    assert len(made) == 1
    save(store, "u", "the website changed its fee page today")
    asyncio.run(ask("What is the fee?"))
    assert len(made) == 2


@pytest.mark.parametrize("text,again", [("what about its fees?", True), ("and MBA?", True), ("Who is the principal of the college", False)])
def test_follow_up_detection(text, again):
    from app import main
    assert (len(text.split()) < 5 or bool(main.REFERS_BACK.search(text))) == again


def test_answer_that_could_not_be_reviewed_is_not_shown(monkeypatch):
    text, how = _chat(monkeypatch, ["The fee is ₹1,15,000 [1].", "", ""])
    assert how == "withheld" and "1,15,000" not in text


def test_advice_to_look_elsewhere_is_removed_without_another_model_call(monkeypatch):
    text, how = _chat(monkeypatch, ["The fee is ₹1,15,000 [1].\nCheck the TSCHE website for cutoffs.", "OK"])
    assert how == "corrected" and "1,15,000" in text and "TSCHE" not in text


def test_busy_provider_is_tried_again(monkeypatch):
    import asyncio
    import httpx
    from app import config, llm
    codes = iter([429, 429, 200])

    def respond(request):
        code = next(codes)
        return httpx.Response(code, text='data: {"choices":[{"delta":{"content":"Hello"}}]}\n\ndata: [DONE]\n' if code == 200 else "")

    async def run():
        monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(respond)))
        return await llm.complete([], 10, 5)
    monkeypatch.setattr(llm, "BUSY_WAITS", (0, 0))
    monkeypatch.setattr(config, "LLM_PROVIDER", "t")
    monkeypatch.setattr(config, "LLM_FALLBACK_PROVIDER", "none")
    monkeypatch.setitem(config.PROVIDERS, "t", {"url": "http://t", "key": "k", "model": "m", "extra": {}})
    assert asyncio.run(run()) == "Hello"


def test_exam_on_the_wrong_date_is_caught():
    from app.grounding import Sources
    s = Sources("MBA | 30.08.2025 (SATURDAY): Legal & Business Environment | 02.09.2025 (TUESDAY): Financial Institutions, Markets and Services\n"
                "MBA | 30.08.2025 (SATURDAY): Legal & Business Environment | 02.09.2025 (TUESDAY): E-Business\n"
                "MBA | 19.08.2025 (TUESDAY): Business Environment")
    assert "02.09.2025" in s.problems("- 30 Aug 2025 (Sat): Legal & Business Environment or E-Business")[0]
    assert s.problems("- 30 August 2025 (Saturday): Legal & Business Environment") == []
    assert s.problems("- 02.09.2025 (Tue): Financial Institutions, Markets and Services or E-Business") == []


def test_busy_model_gives_no_raw_text(store, monkeypatch):
    import asyncio
    from app import llm, main

    async def fail(*a):
        raise llm.LLMError("busy")
    found = [{"title": "Fees", "url": SITE + "fees/", "captured": "2025-10-28", "source": "archive", "kind": "page", "text": "unrelated raw text"}]
    monkeypatch.setattr(main, "store", store)
    monkeypatch.setattr(main, "grounded_answer", fail)
    monkeypatch.setattr(main, "analytics", lambda *a: None)
    monkeypatch.setattr(main, "retriever", type("R", (), {"search": lambda self, q: (0.9, found)})())
    main.checked.clear()

    async def ask():
        return "".join([e async for e in main.answer(main.ChatIn(message="What is the fee?"))])
    out = asyncio.run(ask())
    assert "busy" in out and "unrelated raw text" not in out and not main.checked


def test_backup_answers_at_once_when_the_main_model_is_busy(monkeypatch):
    import asyncio
    import httpx
    from app import config, llm
    asked = []

    def respond(request):
        model = json.loads(request.content)["model"]
        asked.append(model)
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n') if model == "b2" else httpx.Response(429)

    async def run():
        monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(respond)))
        return await llm.complete([], 10, 5)
    monkeypatch.setattr(llm, "BUSY_WAITS", (60,))  # a wait would make this time out
    monkeypatch.setattr(config, "LLM_PROVIDER", "t")
    monkeypatch.setattr(config, "LLM_FALLBACK_PROVIDER", "b")
    for n, m in (("t", "m"), ("b", "b1,b2")):
        monkeypatch.setitem(config.PROVIDERS, n, {"url": "http://t", "key": "k", "model": m, "extra": {}})
    assert asyncio.run(run()) == "Hi" and asked == ["m", "b1", "b2"]


def test_groq_citations_are_made_plain():
    from app import main
    assert main.plain_citations("Fee is 5【2†L1-L3】.") == "Fee is 5[2]."


def test_added_lines_of_a_correction_are_kept():
    from app.grounding import apply_edits
    assert apply_edits("a\nb\nc", "2| DELETE\n3| DELETE\n4| x\n5| y") == "a\nx\ny"
    assert apply_edits("a\nb\nc", "2| x\n2| y") == "a\nx\ny\nc"


def test_correction_that_loses_an_exam_is_not_shown(monkeypatch):
    context = "MBA | 19.08.2025 (TUESDAY): Business Economics | 21.08.2025 (THURSDAY): Research Methodology"
    draft = "- 19.08.2025: Business Economics\n- 21.08.2025: Research Methodology"
    text, how = _chat(monkeypatch, [draft, "Line 2 is wrong", "2| DELETE"], context)
    assert how == "withheld" and "Business Economics" not in text


def test_stalled_model_is_replaced_by_the_backup(monkeypatch):
    import asyncio
    from app import config, llm

    async def fake(name, *a):
        yield "half an ans" if name == "t" else "whole answer"
        if name == "t":
            await asyncio.sleep(30)
    monkeypatch.setattr(llm, "_stream", fake)
    monkeypatch.setattr(llm, "PATIENCE", 0.05)
    monkeypatch.setattr(config, "LLM_PROVIDER", "t")
    monkeypatch.setattr(config, "LLM_FALLBACK_PROVIDER", "b")
    for n in "tb":
        monkeypatch.setitem(config.PROVIDERS, n, {"url": "http://t", "key": "k", "model": n, "extra": {}})
    assert asyncio.run(llm.complete([], 10, 5)) == "whole answer"


def test_alternative_subjects_of_a_timetable_are_never_lost():
    from app.grounding import Sources
    from app.timetables import label_rows
    text = label_rows("MBA R22 Regulations\nBRANCH | DATE\nMBA | 30.08.2025 (SATURDAY): Legal Environment | 02.09.2025 (TUESDAY): Financial Institutions\n"
                      "MBA | 30.08.2025 (SATURDAY): Legal Environment | 02.09.2025 (TUESDAY): E-Business\n"
                      "MBA R19 Regulations\nBRANCH | DATE\nMBA | 02.09.2025 (TUESDAY): Indian Ethos & Values\n"
                      "B.Tech R22 Regulations\nBRANCH | DATE\nCSE | 04.09.2025 FN (THURSDAY): Advanced Databases | 04.09.2025 AN (THURSDAY): Open Design\n"
                      "CSE | 04.09.2025 FN (THURSDAY): Language Processing\nCSE-DS | 04.09.2025 FN (THURSDAY): Advanced Databases")
    assert "MBA (R22) | 02.09" not in text and "MBA (R19) | 02.09.2025 (TUESDAY): Indian" in text and text.count("MBA (R22)") == 2
    s = Sources(text)
    assert s.complete("- 2 Sep 2025 (Tue): Financial Institutions [1]") == "- 2 Sep 2025 (Tue): Financial Institutions or E-Business [1]"
    assert s.complete("- 2 Sep 2025: Indian Ethos & Values") == "- 2 Sep 2025: Indian Ethos & Values"  # the other regulation
    assert s.complete("- 30 Aug 2025: Legal Environment or Legal Environment [1]") == "- 30 Aug 2025: Legal Environment [1]"
    both = "- 2 Sep 2025: Financial Institutions\n- 2 Sep 2025: E-Business"
    assert s.complete(both) == both
    assert s.complete("- 4 Sep 2025: Advanced Databases") == "- 4 Sep 2025: Advanced Databases"  # CSE-DS has no alternative
    assert s.complete("E-Business is on 2 Sep 2025.", "When is the E-Business exam?") == "E-Business is on 2 Sep 2025."


def test_rows_without_a_branch_column_are_never_merged():
    from app.grounding import Sources
    s = Sources("B.Tech R22 Regulations\nComputer Networks | 02.09.2025 FN (TUESDAY): Deep Learning\nComputer Networks | 02.09.2025 FN (TUESDAY): Web Design")
    assert s.complete("- 02.09.2025: Deep Learning") == "- 02.09.2025: Deep Learning"


def test_table_with_a_faint_left_border_keeps_its_first_column():
    import cv2
    from app.ocr import _tables
    img = np.full((500, 1000, 3), 255, np.uint8)
    for y in range(50, 451, 80):
        cv2.line(img, (40, y), (960, y), (0, 0, 0), 2)
    for x in (270, 500, 730, 960):  # no line at x=40
        cv2.line(img, (x, 50), (x, 450), (0, 0, 0), 2)
    (cells,) = _tables(img)
    assert len(cells) == 20 and sum(c[0] < 100 for c in cells) == 5


def test_review_that_only_repeats_the_answer_names_no_problem():
    from app.grounding import is_ok
    draft = "The sources do not mention a swimming pool. They list clubs only [1]."
    assert is_ok("The sources do not mention a swimming pool. They list clubs only.", draft)
    assert not is_ok("They list clubs only; the source also lists a sports complex.", draft)
    assert is_ok("OK")


def test_page_of_bare_year_labels_is_recognised():
    from app.retrieval import year_shell
    assert year_shell("Placements\n## Students Placed\n2021-2025\n2020-2024\n2019-2023\n## Internships\n2024-25")
    assert not year_shell("Quick Facts\n## Quick Facts 2025\n- 600+ Students Placed\n- 20 LPA offered by Vivnovation\n2024-2025")
    assert not year_shell("Academic Calendar\n- B.Tech Calendar 2025-26 (https://vjit.edu.in/a.pdf)\n- Calendar 2024-25 (https://vjit.edu.in/b.pdf)")


def test_rank_glued_to_a_year_by_the_scan_is_found():
    from app.grounding import Sources
    s = Sources("HYDERABAD / PRIVATE COLLEGES.202582ND / RANK IN INDIA")
    assert s.problems("- 82nd rank in India (2025) [2]") == []
    assert s.problems("- 83rd rank in India [2]")


def test_only_the_unsupported_sentence_is_dropped():
    from app.grounding import Sources, prune
    s = Sources("Quick Facts 2025\n- 20 LPA offered by Vivnovation\n- Average pay package- 5.2 LPA")
    out = prune("The highest package was 20 LPA. Quick Facts 2025 lists 20 LPA offered by Vivnovation [1].", s)
    assert out == "Quick Facts 2025 lists 20 LPA offered by Vivnovation [1]."
    out = prune("Quick Facts 2025 lists 20 LPA offered by Vivnovation. The fee is Rs. 99,000 [1].", s)
    assert out == "Quick Facts 2025 lists 20 LPA offered by Vivnovation. [1]"


def test_possessive_name_is_found():
    from app.grounding import Sources
    s = Sources("For Girls Hostel / Mrs. T. Swetha / 8897962016")
    assert s.problems("Mrs. T. Swetha's phone number is 8897962016 [1].") == []
    assert s.problems("Mrs. T. Swathi's phone number is 8897962016 [1].")


def test_a_gap_cites_no_source():
    from app.grounding import bare_absence
    assert bare_absence("The sources do not state the NRI quota fee. [1][2][3]") == "The sources do not state the NRI quota fee."
    kept = "Fee is Rs.500/- per subject [1]. The sources do not state the last date."
    assert bare_absence("Fee is Rs.500/- per subject [1]. The sources do not state the last date [2].") == kept
    assert bare_absence("It does not state which is highest; 20 LPA was offered [1].") == "It does not state which is highest; 20 LPA was offered [1]."


def test_revaluation_pins_the_newest_notices(tmp_path):
    from app.retrieval import TOPIC_PAGES
    paths = [path for words, path, *_ in TOPIC_PAGES if words.search("What is the revaluation fee?")]
    assert paths and "%" in paths[0] and "rc-rv" in paths[0]
    assert [p for w, p, *_ in TOPIC_PAGES if w.search("RC/RV last date")]


def test_revaluation_also_pins_the_two_week_rule():
    from app.retrieval import TOPIC_PAGES
    rules = [t for t in TOPIC_PAGES if len(t) == 4 and t[0].search("Can I apply for revaluation after a month?")]
    assert rules and "regulations" in rules[0][1] and "revaluation" in rules[0][2]


def test_a_repeated_draft_ending_in_ok_is_ok():
    from app.grounding import is_ok
    d = "Rs.500 per subject for MBA IV Semester July 2025 [1], B.Tech II and III Semester June 2025 [2], and M.Tech III Semester July 2025 [3]."
    assert is_ok(d + "OK", d) and is_ok(d + "\nOK", d)
    assert not is_ok("Rs.600 per subject for MBA IV Semester July 2025 is wrong; the source says Rs.500 for all of these exams [1].", d)
    assert is_ok("OK")


def test_only_time_limit_questions_get_the_rule_note():
    from app.main import TIME_LIMIT
    assert TIME_LIMIT.search("Can I apply for revaluation after one month of results?")
    assert TIME_LIMIT.search("How many days do I have to apply for recounting?")
    assert not TIME_LIMIT.search("What is the revaluation fee?")
    assert not TIME_LIMIT.search("How long is the B.Tech course?")
    assert TIME_LIMIT.search("How long do I have to apply for revaluation?")
    assert not TIME_LIMIT.search("What was the last date to apply for RC/RV of the June 2025 B.Tech exams?")
