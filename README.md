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

To add the button to a real website, host this server on a public HTTPS address (see [Deploy](#deploy)) and put one line
before `</body>`:

```html
<script src="https://YOUR-CHATBOT-ADDRESS/widget.js" defer></script>
```

## Deploy

### What the server needs

- **A machine that is always on.** The website refresh runs inside the server process, so platforms that put an idle app to
  sleep or start it fresh for each request (serverless, most free tiers) do not suit it.
- **One process only.** Answer reuse, rate limiting and the refresh schedule are kept in memory. Do not use `--workers`, and
  do not run copies behind a load balancer.
- **At least 2 GB of RAM** (the server uses about 1.1 GB with the search models loaded) and **2 GB of free disk** that persists
  across restarts. The search models take about 500 MB in the Hugging Face cache (`~/.cache/huggingface`), and the website text
  in `knowledge/runtime/` takes about 60 MB and grows with the site.
- **Python 3.10 or newer**, with outbound internet access to `vjit.edu.in`, `web.archive.org`, `huggingface.co` (first start
  only), `integrate.api.nvidia.com` and `api.groq.com`.
- **API keys with enough capacity.** Each new question needs two to three model calls, and free keys refuse calls when many
  arrive at once.

### On an Ubuntu server

These steps assume Ubuntu 22.04 or 24.04, a user named `vjit`, and a domain name such as `chat.example.edu` whose DNS A record
points at the server.

1. Install the system packages (`libgl1` and `libglib2.0-0` are needed by OpenCV, which the OCR uses):

   ```
   sudo apt update
   sudo apt install -y git python3-venv python3-pip libgl1 libglib2.0-0
   ```

2. Get the code and install it:

   ```
   git clone https://github.com/rohan36389/College-chatbot.git ~/College-chatbot
   cd ~/College-chatbot
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

3. Create `.env` from the example, add the API keys, and make it readable by this user only:

   ```
   cp .env.example .env
   nano .env
   chmod 600 .env
   ```

   Never commit `.env`: `.gitignore` already leaves it out.

4. Run the server as a service, so it starts on boot and restarts if it stops. Create `/etc/systemd/system/vjit-chatbot.service`:

   ```ini
   [Unit]
   Description=VJIT Assistant
   After=network-online.target
   Wants=network-online.target

   [Service]
   User=vjit
   WorkingDirectory=/home/vjit/College-chatbot
   ExecStart=/home/vjit/College-chatbot/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --forwarded-allow-ips 127.0.0.1
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```

   Then start it:

   ```
   sudo systemctl daemon-reload
   sudo systemctl enable --now vjit-chatbot
   journalctl -u vjit-chatbot -f
   ```

   The first start downloads the search models and reads the whole website, which takes a while, especially the OCR of scanned
   PDFs. Check progress with `curl http://127.0.0.1:8000/api/status`. The server listens on 127.0.0.1 only, so it is not
   reachable from outside until the next step.

5. Put HTTPS in front of it. [Caddy](https://caddyserver.com/docs/install) gets and renews the certificate by itself. After
   installing it, replace `/etc/caddy/Caddyfile` with:

   ```
   chat.example.edu {
       reverse_proxy 127.0.0.1:8000
   }
   ```

   Then run `sudo systemctl reload caddy`. Open ports 80 and 443 in the firewall, and leave port 8000 closed:

   ```
   sudo ufw allow OpenSSH
   sudo ufw allow 80,443/tcp
   sudo ufw enable
   ```

   If you use nginx instead, keep its default `proxy_buffering` (the server already sends `X-Accel-Buffering: no`, so answers
   still stream) and pass `X-Forwarded-For`, so the rate limit (20 questions a minute) counts each visitor separately.

6. Open `https://chat.example.edu`, ask a question, then add the `<script>` line above to the college website, using that
   address.

### Keeping it running

- **Update the code:** `git pull`, then `.venv/bin/pip install -r requirements.txt` and `sudo systemctl restart vjit-chatbot`.
  The website text in `knowledge/runtime/` is kept, so a restart does not read the whole site again.
- **Refresh the website text by hand:** on the server, run `curl -X POST "http://127.0.0.1:8000/api/refresh?full=true"`. Requests
  that arrive through the proxy are refused, so nobody can start one from outside.
- **Logs:** `journalctl -u vjit-chatbot` shows each answer's stage times, and model or crawl failures.
- **Backups:** `knowledge/runtime/` can always be rebuilt by a refresh, so back it up only to save the time of a full read.
  `analytics.db` holds every question visitors asked: keep it on the server, and delete old rows if the college's privacy rules
  require it.
- **Do not publish the demo copy of the college homepage.** `demo/` is not in the repository, and `/demo` is only served when
  that folder exists, so do not run `tools.make_demo` on the public server.

### With Docker

The `Dockerfile` builds an image with everything the server needs, including the search and OCR models, so the container
starts without downloading them. It runs as an ordinary user and keeps the website text and `analytics.db` in `/data`. The
requirements above still apply, except that Python comes in the image; the image itself takes about 4 GB of disk.

1. Install Docker with the Compose plugin, get the code and create `.env` as in steps 2 and 3 above (skip the `venv` and
   `pip` lines).
2. Build and start it:

   ```
   docker compose up -d --build
   docker compose logs -f
   ```

   `docker-compose.yml` publishes the server on `127.0.0.1:8000` only, keeps `/data` in the `chatbot-data` volume, restarts the
   container if it stops, and sets the data paths so they win over the ones in `.env`. The first start reads the whole
   website, as above.
3. Put HTTPS in front of it with Caddy or nginx on the host, exactly as in step 5 above. Compose sets `FORWARDED_ALLOW_IPS=*`
   so that the rate limit sees each visitor's address. That is safe only because the port is reachable from the host alone:
   do not change it to `8000:8000`, or anyone could reach the server directly and pretend to be anyone.

Day-to-day commands, run from the project folder:

- **Update:** `git pull`, then `docker compose up -d --build`. The volume keeps the website text.
- **Refresh by hand:** `docker compose exec chatbot python -c "import urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:8000/api/refresh?full=true', method='POST')).read().decode())"`
  (the image has no `curl`; the request must come from inside the container).
- **Status:** `docker compose ps` shows `healthy` once the server answers. The health check allows 5 minutes for the start.
- **Back up the question log:** `docker compose cp chatbot:/data/analytics.db ./analytics-backup.db`.

Without Compose, the same container is:

```
docker build -t vjit-chatbot .
docker run -d --name vjit-chatbot --restart unless-stopped --env-file .env \
  -e VECTOR_DB_PATH=/data/vector_store.db -e SQLITE_DB_PATH=/data/analytics.db -e FORWARDED_ALLOW_IPS="*" \
  -p 127.0.0.1:8000:8000 -v chatbot-data:/data vjit-chatbot
```

Keep the two `-e ..._PATH` settings: `.env.example` points both databases inside the app folder, which the container user
cannot write to.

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
