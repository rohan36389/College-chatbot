# VJIT Assistant

A chatbot that answers questions about Vidya Jyothi Institute of Technology from the college website, with sources.

## Run it

```
pip install -r requirements.txt
copy .env.example .env        (then add your API keys)
python -m uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000. Use Python 3.10 or newer. The first start downloads the search models (about 500 MB, if they are
not already cached) and reads the whole website. You can chat while that runs. Run one server process only (no `--workers`).

## Chat button and demo website

Open http://127.0.0.1:8000/demo/ to see the chat button on a local copy of the college homepage. Build or update that copy with
`python -m tools.make_demo`, then restart the server. The copy is for local testing only: do not publish it. It contains none of
the website's own scripts, its forms send nothing, and links to broken pages open archived copies.

To add the button to a real website, host this server on a public HTTPS address and put one line before `</body>`:

```html
<script src="https://YOUR-CHATBOT-ADDRESS/widget.js" defer></script>
```

## How the website refresh works

| Run | Default | What it does |
|---|---|---|
| Quick | every 60 minutes | Homepage, notifications, timetables, placements, admissions, contact and any new links |
| Full | every 24 hours | Every page and the linked PDFs. Pages removed from the website are removed here too |

Change the timing with `REFRESH_INTERVAL_MINUTES` and `FULL_REFRESH_HOURS` in `.env`. Refreshes only happen while the server
is running; overdue ones start when it comes back. Only text that changed is processed again.

Start one by hand, on the server itself: `curl -X POST "http://127.0.0.1:8000/api/refresh?full=true"`

**When the live site is broken:** if most of five known pages fail, the crawler keeps what it has, reads the newest Internet
Archive copies, and labels them with their capture date. Once the live pages work again, the next hourly run switches back to
them automatically.

## How an answer is made

1. A follow-up question is rewritten so it makes sense on its own.
2. Hybrid search: vector search (meaning) and keyword search (exact words) each rank the website text, the two rankings are
   combined, and a reranker picks the best passages. A year range such as 2024-25 is also searched as 2024-2025, as the website
   writes it. Questions about placements always get the Quick Facts page and questions about rankings the Ranking and Awards
   page (`TOPIC_PAGES` in `app/retrieval.py`), because those hold the year-by-year figures. Questions about
   revaluation or recounting get the three newest RC/RV notice PDFs, which hold the fees and last dates. They also get the clause of the
   newest regulations that sets the time limit (within 2 weeks of the results); a question about a time limit asks the model to
   give that rule first and say whether the case asked about falls within it. Short pages are passed whole, and
   pages that are only a list of year labels (their tables were never archived) are ranked down.
3. The model drafts an answer only from those passages.
4. `app/grounding.py` checks the draft before anyone sees it. Code checks that every number, date, amount, link, email, titled
   name, option list and "highest"-type claim is in the passages, and that each exam stands next to its own date; then the model
   compares each statement with them. Only the faulty lines are corrected, and any sentence that still has an unsupported fact is
   removed (a table row or list item is removed whole). An answer that could not be reviewed is not shown.
   A sentence that only says something is not on the website cites no source.
5. A checked answer is kept in memory and reused when the same question is asked again on the same day, until the website text
   changes. Questions that follow on from a conversation are always answered afresh.
6. `NVIDIA_MODEL` may also list several models, separated by commas: the next one answers when the first is down (NVIDIA
   sometimes marks a model "DEGRADED"). `nemotron-3.5-super-vl-120b-a12b` was tested for this and passed the same checks.
7. If NVIDIA is busy (HTTP 429), fails or takes over 12 seconds, Groq takes over that step at once (`LLM_FALLBACK_PROVIDER=groq`). Its models are tried
   in the order listed in `GROQ_MODEL`. The same checks apply whichever model writes. If both are busy, they are tried again for
   about 10 seconds; after that the user is asked to try again and given the closest pages. `openai/gpt-oss-20b` was tested as
   a backup and left out: it took a former principal for the current one.

Most of the waiting time is the model writing, so answers are kept short (`BRIEF` in `app/main.py`). `server.log` or the console
shows how long each stage took. Every new question needs two to three model calls, and the free NVIDIA key refuses calls when
many come at once; for real traffic, use a key with a higher limit. Groq's free limit
(8,000 tokens a minute for each model) covers only one or two model calls a minute per model, so it fills gaps but cannot carry
the traffic alone.

## Files

- `app/crawler.py` refresh logic, `app/extract.py` page and PDF text, `app/store.py` database
- `app/ocr.py` text recognition for scanned PDFs
- `app/retrieval.py` search, `app/llm.py` model providers, `app/main.py` server and prompt
- `static/index.html` chat page
- `tests/` run with `python -m pytest tests`; `tests/ask.py` asks a running server a set of real questions

`analytics.db` records each question, its sources and response time, so you can see what people ask. It stays on this machine.

## Known limits

- Scanned PDFs are read with OCR (first `OCR_MAX_PAGES` pages, default 20), so small misreadings are possible. Scanned
  feedback forms are skipped because they hold individual people's responses.
- Text inside images on web pages is not read.
- The year-by-year placement tables are loaded separately by the website and were never archived, so they are missing until
  the live pages work again.
