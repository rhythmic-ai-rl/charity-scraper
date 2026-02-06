# Charity Contact Scraper

A small Flask web app that looks up Scottish charities on the OSCR register, finds each charitys website, crawls a few key pages (homepage + contact-like URLs), and extracts contact emails and phone numbers.

The UI is a single page that streams realtime logs and results back from the server while the scrape runs. You can download a CSV of all results at any time and resume long bulk scrapes after a network error.

---

## Features

- **Single or bulk input**
  - Enter a single charity number (e.g. `SC047357`), or
  - Paste a list of charity numbers (one per line, or separated by commas/spaces).
- **OSCR lookup**
  - For each number, the app fetches the OSCR charity details page at:
    - `https://www.oscr.org.uk/about-charities/search-the-register/charity-details?number=<CHARITY_NUMBER>`
  - It parses the page to find the registered website URL.
- **Target-site crawling**
  - The crawler starts from the charity website and:
    - Stays on the same site by root domain.
    - Crawls up to `MAX_PAGES_PER_SITE` pages (currently 10).
    - Follows links that look like contact-related pages (`/contact`, `contact-us`, etc.).
    - Extracts emails and phone numbers from page HTML, JSON-LD, `mailto:` / `tel:` links, and some common obfuscation schemes.
- **Streaming UI**
  - The `/api/scrape` endpoint streams [NDJSON](https://ndjson.org/) over HTTP.
  - The frontend uses `fetch` + `ReadableStream` to update:
    - A realtime log pane.
    - A result table (charity number, website, emails, phones).
- **CSV export**
  - A "Download CSV" button builds a client-side CSV of all collected results.
  - You can download even if the scrape was interrupted mid-way (partial results only).
- **Resume after network errors**
  - The frontend tracks which charity numbers have already produced a result.
  - If a network error occurs while streaming:
    - Partial results remain on screen and are still downloadable as CSV.
    - The bulk input is automatically repopulated with only the remaining charity numbers.
    - Clicking **Scrape** again continues from where you left off.
- **Robots.txt handling**
  - The app can serve a `robots.txt` file from the project directory, or fall back to an allow-all default.
- **Optional HTTP basic auth**
  - If `BASIC_AUTH_USER` and `BASIC_AUTH_PASS` are set in the environment, the UI and API are protected with basic auth.

---

## Code Structure

- `app.py`  
  Single-file Flask application containing:
  - Flask routes (`/` UI, `/api/scrape`, `/robots.txt`).
  - HTML/JS for the frontend (embedded template string).
  - OSCR lookup logic.
  - Crawler / contact extraction logic.
  - Logging helpers.

---

## Running Locally (Development)

1. **Create and activate a virtual environment** (optional but recommended):

   ```bash
   python -m venv .venv
   source .venv/bin/activate  # on Windows: .venv\\Scripts\\activate
   ```

2. **Install dependencies**:

   ```bash
   pip install flask requests beautifulsoup4
   ```

3. **Run the Flask app directly**:

  ```bash
  python app.py
  ```

  By default this starts Flask�s built-in dev server on `http://127.0.0.1:5000/`.

4. **Logging locally**

  The app configures a `StreamHandler` on the Flask logger so that server logs
  appear in your terminal. You can control verbosity with the `LOG_LEVEL`
  environment variable (default `INFO`). For example:

  ```bash
  export LOG_LEVEL=DEBUG
  python app.py
  ```

  You will then see timestamped lines such as `Stream start: processing ...`,
  `Charity 1/…`, crawler request logs, etc.

5. **Open the UI** in your browser:

   - Navigate to `http://127.0.0.1:5000/`.

6. **Optional basic auth** (for local protection):

   ```bash
   export BASIC_AUTH_USER=myuser
   export BASIC_AUTH_PASS=mypassword
   python app.py
   ```

   You will be prompted for credentials when accessing the UI or API.

---

## Scraping Behaviour

### OSCR lookup

- For each charity number, the app:
  1. Builds the OSCR URL: `BASE_OSCR_URL + number`.
  2. Issues a `GET` using the `requests` library.
  3. Parses the HTML with BeautifulSoup to find the charitys website field.

If OSCR returns an error (HTTP 4xx/5xx) or parsing fails, the charity gets `Website = N/A`, but the scrape continues with the next charity.

### Site crawling

- Starting from the resolved `website` URL:
  - Crawl stays within the same **root domain** (e.g. `www.example.co.uk` and `contact.example.co.uk` both treated as `example.co.uk`).
  - A queue of URLs (BFS) is maintained up to `MAX_DEPTH` (currently 1) and `MAX_PAGES_PER_SITE` (currently 10).
  - Before each request, the crawler sleeps for a random delay in `SLEEP_BETWEEN_REQUESTS` to be polite.

- For each fetched page:
  - Emails are detected using a regex, plus logic for:
    - Standard email text.
    - `mailto:` links.
    - Some Cloudflare / NB-communication obfuscation schemes.
    - JSON-LD fields like `email`.
  - Phone numbers are detected using a relaxed phone regex and normalized (digits only or `+` prefix).

- Certain conditions cause an **early stop** for a site:
  - Too many 403s from the site (beyond `MAX_403_BEFORE_STOP`).
  - If a likely contact page has been visited and at least one email **and** one phone number have been found.

- **Per-request timeout** inside the app:

  ```python
  MAX_DEPTH = 1
  MAX_PAGES_PER_SITE = 10
  REQUEST_TIMEOUT = 12
  ```

  - Each OSCR and website HTTP request uses `timeout=REQUEST_TIMEOUT` (12 seconds).
  - If a request fails or times out, it is logged and the URL is skipped; the overall scrape continues.

---

## Frontend Behaviour

- The UI is rendered from a template string (`PAGE`) inside `app.py`.
- It uses plain browser `fetch()` with a `ReadableStream` reader to consume the NDJSON stream from `/api/scrape`.
- Messages from the server are JSON lines of various `type`s:
  - `log`  
    Text to append to the realtime log panel.
  - `result`  
    One charitys final result: `number`, `website`, `emails`, `phones`.
  - `done`  
    Indicates the server has finished with the current batch.
  - `hb`  
    Heartbeat messages to keep long connections alive; not shown in the UI.

### Partial results and CSV

- **Results table** is updated immediately when each `result` message arrives.
- **CSV download**:
  - Enabled as soon as at least one result has been received.
  - Always uses the current `results` array in the browser (even if the stream ended with an error).

### Resume support

- The frontend keeps a `Set` of `completedNumbers` (charities that have produced a result).
- When you click **Scrape**:
  - It parses the numbers from the current input (single or bulk).
  - It computes `toScrape = allNumbers - completedNumbers`.
  - It posts only `toScrape` to the scrape API.
- On a network error (e.g. browser shows "Network error"):
  - All rows collected so far remain visible.
  - CSV stays available.
  - The bulk textarea is repopulated with only the remaining numbers; you can simply click **Scrape** again to continue.

### Mounting under a portal (e.g. /charity)

In production you may host this app behind a navigation portal (for example,
your main tooling site at `/` with the charity scraper reachable at
`/charity`). The frontend automatically chooses the correct API path:

- If the page path starts with `/charity`, it calls `/charity/api/scrape`.
- Otherwise (local dev at `/` or a root deployment), it calls `/api/scrape`.

This means you don’t need to change the Flask route (`/api/scrape`) when
mounting the app behind a portal; only the portal’s routing and reverse proxy
need to direct `/charity` to the charity app.

---

## Deployment Notes (Gunicorn + systemd)

In production, the app is typically run behind Gunicorn and a reverse proxy (e.g. Nginx).

### Example Gunicorn command

The process list you shared shows something like:

```bash
/opt/tooling-portal/.venv/bin/python3 \
  /opt/tooling-portal/.venv/bin/gunicorn \
  -w 2 -b 127.0.0.1:5001 \
  --timeout 1080 \
  apps.charity.app:app
```

Key points:

- `apps.charity.app:app` is the Flask application object.
- `--timeout 1080` sets Gunicorns worker timeout to 1080 seconds (18 minutes).
- Long-running scrapes rely on this timeout being **higher** than any reasonable overall scrape duration.

### systemd service

On your server, this is managed by a unit such as:

```ini
[Unit]
Description=Charity Flask App
After=network.target

[Service]
User=www-data
WorkingDirectory=/opt/tooling-portal
ExecStart=/opt/tooling-portal/.venv/bin/python3 /opt/tooling-portal/.venv/bin/gunicorn -w 2 -b 127.0.0.1:5001 --timeout 1080 apps.charity.app:app
Restart=always

[Install]
WantedBy=multi-user.target
```

To adjust the Gunicorn timeout or other parameters:

```bash
sudo systemctl edit --full charity.service
# edit ExecStart line
sudo systemctl daemon-reload
sudo systemctl restart charity.service
sudo systemctl status charity.service
```

### Reverse proxy timeouts

If you still see browser-level "Network error" on very long scrapes even with a generous Gunicorn `--timeout`, the next place to check is your reverse proxy (e.g. Nginx):

- `proxy_read_timeout`
- `proxy_send_timeout`

These should be set high enough to allow a long-running streaming response from `/api/scrape`.

---

## Environment Variables

- `BASIC_AUTH_USER` / `BASIC_AUTH_PASS`  
  Optional basic auth credentials. When set, all requests to `/` and `/api/scrape` require HTTP Basic authentication.

- `ROBOTS_TXT`  
  Optional robots.txt content to serve if no `robots.txt` file exists alongside `app.py`.

(There is currently **no** environment variable override for the in-app `REQUEST_TIMEOUT`; it is fixed at 12 seconds.)

---

## Known Limitations

- The crawler is intentionally shallow and conservative to avoid large crawl loads.
- Some heavily obfuscated or JavaScript-only contact details may not be detected.
- Occasional request errors/log entries like `HTTPConnectionPool(... timeout=12)` are expected for slow or misconfigured target sites; the app logs and skips those URLs while continuing the bulk scrape.

---

## Troubleshooting

- **Browser shows "Network error" mid-scrape**
  - Check server logs (`journalctl -u charity.service`) for:
    - Gunicorn worker timeouts.
    - Reverse proxy timeouts.
  - Ensure Gunicorn `--timeout` and any proxy timeouts are set high enough.
  - Use the resume feature: download the CSV of partial results and click **Scrape** again to continue with remaining charities.

- **A specific site always logs `HTTPConnectionPool` timeouts**
  - This typically indicates the target site is down, very slow, or blocking the crawler. The app will move on to other charities automatically.
