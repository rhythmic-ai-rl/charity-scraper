from __future__ import annotations

import json
import os
import random
import re
import time
from collections import deque
import base64
import logging
from typing import Deque, Dict, Generator, Iterable, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urldefrag

import requests
from bs4 import BeautifulSoup
from flask import Flask, Response, render_template_string, request, send_from_directory
from requests.exceptions import SSLError, RequestException, ConnectionError

app = Flask(__name__)

# =========================
# CONFIG
# =========================

BASE_OSCR_URL = "https://www.oscr.org.uk/about-charities/search-the-register/charity-details?number="

MAX_DEPTH = 1
MAX_PAGES_PER_SITE = 10
REQUEST_TIMEOUT = 12
SLEEP_BETWEEN_REQUESTS = (0.6, 1.4)
SLEEP_BETWEEN_CHARITIES = (0.5, 1.0)

CONTACT_KEYWORDS = (
    "contact", "get in touch", "get-in-touch", "reach us", "call us", "email",
    "about", "team", "staff", "people", "directory", "who we are", "support",
)

# If a site returns many 403s, stop early to avoid long crawls
MAX_403_BEFORE_STOP = 3

# Optional basic auth (recommended). Set env vars:
# BASIC_AUTH_USER, BASIC_AUTH_PASS
BASIC_AUTH_USER = os.environ.get("BASIC_AUTH_USER", "")
BASIC_AUTH_PASS = os.environ.get("BASIC_AUTH_PASS", "")

# =========================
# Server-side logging
# =========================
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

# Configure logging so that local runs show structured logs in the terminal.
try:
  handler = logging.StreamHandler()
  formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
  handler.setFormatter(formatter)

  if not app.logger.handlers:
    app.logger.addHandler(handler)
  else:
    for _h in app.logger.handlers:
      try:
        _h.setFormatter(formatter)
      except Exception:
        pass

  app.logger.setLevel(LOG_LEVEL)
  # Align Werkzeug (Flask dev server) logs with the same level
  logging.getLogger("werkzeug").setLevel(LOG_LEVEL)
except Exception:
  pass

def _srv_log(msg: str):
  try:
    app.logger.info(msg)
  except Exception:
    pass

# =========================
# UI (same look, plus CSV download)
# =========================
PAGE = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Charity Contact Scraper</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;700;900&display=swap" rel="stylesheet">
  <style>
    /* Load Orbitron */
@import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@400;700;900&display=swap');

/* Apply Orbitron to h1 */
h1 {
  font-family: 'Orbitron', 'Montserrat', system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif;
  font-weight: 900;
  letter-spacing: 0.02em; /* optional */
}

    :root{
      --bg: #1B1B1B;
      --text: #DAD6DA;
      --accent: #04FFA3;
      --panel: #111;
      --panel2: #000;
      --log: #39FF14;
      --border: #2a2a2a;
    }
    body{ margin:0; background:var(--bg); color:var(--text);
      font-family:'Montserrat',system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif; }
    .wrap{ max-width:1100px; margin:0 auto; padding:26px 18px 48px; }

    .logo{ display:flex; justify-content:center; margin:8px 0 20px; }
    .logo img{
      max-width:280px; height:auto; object-fit:contain;
      border:0; border-radius:0; background:transparent; padding:0;
    }

    h1{ margin:0 0 6px; font-size:22px; text-align:center; }
    p.sub{ margin:0 0 22px; text-align:center; opacity:0.9; line-height:1.45; }

    .card{ border:1px solid var(--border); border-radius:16px;
      background:rgba(255,255,255,0.02); padding:18px; }

    label{ display:block; margin:12px 0 8px; font-weight:700; }
    input[type=text], textarea{
      width:100%; box-sizing:border-box; padding:12px 12px;
      border-radius:12px; border:1px solid var(--border);
      background:var(--panel); color:var(--text); outline:none;
    }
    textarea{ min-height:140px; resize:vertical; }

    .row{ display:grid; grid-template-columns:1fr; gap:14px; }
    @media (min-width: 900px){
      .row{ grid-template-columns:1fr 1fr; }
    }

    .actions{ display:flex; gap:12px; align-items:center; margin-top:14px; flex-wrap:wrap; }
    button{
      background:var(--accent); color:#0b0b0b; border:0;
      padding:11px 16px; border-radius:12px; font-weight:900; cursor:pointer;
    }
    button.secondary{
      background: transparent;
      color: var(--text);
      border: 1px solid var(--border);
      font-weight: 700;
    }
    button:disabled{ opacity:0.5; cursor:not-allowed; }

    .hint{ opacity:0.85; font-size:13px; }
    .pill{
      display:inline-block; padding:3px 10px; border:1px solid var(--border);
      border-radius:999px; background:rgba(0,0,0,0.25); font-size:12px; opacity:0.9;
    }

    .panels{ display:grid; grid-template-columns:1fr; gap:14px; margin-top:16px; }
    @media (min-width: 900px){
      .panels{ grid-template-columns:1fr 1fr; }
    }

    .panel{ border:1px solid var(--border); border-radius:16px; overflow:hidden; }
    .panel .head{
      padding:10px 12px; background:rgba(255,255,255,0.03);
      border-bottom:1px solid var(--border); font-weight:800;
      display:flex; justify-content:space-between; align-items:center;
    }

    #log{
      background:var(--panel2); color:var(--log);
      padding:12px; height:320px; overflow:auto;
      font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,"Liberation Mono",monospace;
      font-size:12.5px; line-height:1.45; white-space:pre-wrap;
    }

    .table-wrap{ background:var(--panel); padding:10px 12px; overflow:auto; max-height:320px; }
    table{ width:100%; border-collapse:collapse; font-size:13px; }
    th, td{ padding:10px 8px; border-bottom:1px solid #262626; vertical-align:top; }
    th{ text-align:left; opacity:0.9; position:sticky; top:0; background:var(--panel); }
    a{ color:var(--accent); text-decoration:none; }
    a:hover{ text-decoration:underline; }
    ul{ margin:0; padding-left:18px; }
    .small{ font-size:12px; opacity:0.9; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="logo"><img src="/static/logo.png" alt="Logo" /></div>

    <h1>Charity Contact Scraper</h1>
    <p class="sub">
      Enter <span class="pill">one charity number</span> or paste <span class="pill">a list</span>.
    </p>

    <div class="card">
      <div class="row">
        <div>
          <label for="single">Single charity number</label>
          <input id="single" type="text" placeholder="SC047357" />
          <div class="hint" style="margin-top:8px;">If this is filled in, the bulk box is ignored.</div>
        </div>

        <div>
          <label for="bulk">Bulk list of charity numbers</label>
          <textarea id="bulk" placeholder="SC047357
SC012345
SC099999"></textarea>
          <div class="hint" style="margin-top:8px;">One per line (or separated by spaces/commas).</div>
        </div>
      </div>

      <div class="actions">
        <button id="scrapeBtn">Scrape</button>
        <button id="downloadBtn" class="secondary" type="button" disabled>Download CSV</button>
        <button id="clearBtn" class="secondary" type="button">Clear</button>
        <span class="hint" id="statusText"></span>
      </div>

      <div class="panels">
        <div class="panel">
          <div class="head">
            <span>Realtime logging</span>
            <span class="pill" id="logCount">0 lines</span>
          </div>
          <div id="log"></div>
        </div>

        <div class="panel">
          <div class="head">
            <span>Output</span>
            <span class="pill" id="rowCount">0 rows</span>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th style="width:140px;">Number</th>
                  <th style="width:240px;">Website</th>
                  <th>Emails</th>
                  <th>Phones</th>
                </tr>
              </thead>
              <tbody id="outBody"></tbody>
            </table>
            <div class="small" style="margin-top:10px;">
              Crawl scope: homepage + contact-ish pages, max {{max_pages}} pages, depth {{max_depth}}.
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>

<script>
  const scrapeBtn = document.getElementById('scrapeBtn');
  const clearBtn  = document.getElementById('clearBtn');
  const downloadBtn = document.getElementById('downloadBtn');
  const singleEl  = document.getElementById('single');
  const bulkEl    = document.getElementById('bulk');
  const logEl     = document.getElementById('log');
  const outBody   = document.getElementById('outBody');
  const statusText= document.getElementById('statusText');
  const logCount  = document.getElementById('logCount');
  const rowCount  = document.getElementById('rowCount');

  let logLines = 0;
  let rows = 0;
  let controller = null;

  const results = []; // {number, website, emails, phones}
  const completedNumbers = new Set(); // track which charity numbers have results

  function cleanNumbersClient(single, bulk) {
    single = (single || "").trim();
    bulk = (bulk || "").trim();
    let parts;
    if (single) {
      parts = [single];
    } else {
      parts = (bulk ? bulk.split(/[^A-Za-z0-9]+/) : [])
        .map(p => p.trim())
        .filter(p => p.length);
    }
    const out = [];
    const seen = new Set();
    for (const p of parts) {
      const n = p.toUpperCase();
      if (n && !seen.has(n)) {
        seen.add(n);
        out.push(n);
      }
    }
    return out;
  }

  function appendLog(line){
    logLines++;
    logEl.textContent += line + "\\n";
    logEl.scrollTop = logEl.scrollHeight;
    logCount.textContent = logLines + " lines";
  }

  function addRow(number, website, emails, phones){
    rows++;
    const tr = document.createElement('tr');

    const td1 = document.createElement('td');
    td1.textContent = number;

    const td2 = document.createElement('td');
    if (website && website !== "N/A") {
      const a = document.createElement('a');
      a.href = website;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = website;
      td2.appendChild(a);
    } else {
      td2.textContent = "N/A";
    }

    const td3 = document.createElement('td');
    if (emails && emails.length) {
      const ul = document.createElement('ul');
      for (const e of emails) { const li=document.createElement('li'); li.textContent=e; ul.appendChild(li); }
      td3.appendChild(ul);
    } else td3.textContent = "N/A";

    const td4 = document.createElement('td');
    if (phones && phones.length) {
      const ul = document.createElement('ul');
      for (const p of phones) { const li=document.createElement('li'); li.textContent=p; ul.appendChild(li); }
      td4.appendChild(ul);
    } else td4.textContent = "N/A";

    tr.appendChild(td1); tr.appendChild(td2); tr.appendChild(td3); tr.appendChild(td4);
    outBody.appendChild(tr);
    rowCount.textContent = rows + " rows";
  }

  function resetUI(){
    logEl.textContent = "";
    outBody.innerHTML = "";
    logLines = 0;
    rows = 0;
    results.length = 0;
    completedNumbers.clear();
    logCount.textContent = "0 lines";
    rowCount.textContent = "0 rows";
    statusText.textContent = "";
    downloadBtn.disabled = true;
  }

  clearBtn.addEventListener('click', () => {
    if (controller) controller.abort();
    resetUI();
    singleEl.value = "";
    bulkEl.value = "";
  });

  downloadBtn.addEventListener('click', () => {
    const header = ["charity_number","website","emails","phones"].join(",");
    const lines = [header];

    function csvEscape(v){
      // Avoid newer syntax like nullish coalescing and replaceAll for compatibility
      var s = (v === null || v === undefined) ? "" : String(v);
      // Quote fields containing commas or double quotes
      if (s.indexOf('"') !== -1 || s.indexOf(',') !== -1) {
        return '"' + s.replace(/"/g, '""') + '"';
      }
      return s;
    }

    for (const r of results) {
      lines.push([
        csvEscape(r.number),
        csvEscape(r.website),
        csvEscape((r.emails||[]).join(" | ")),
        csvEscape((r.phones||[]).join(" | ")),
      ].join(","));
    }

    const blob = new Blob([lines.join("\\n")], {type:"text/csv;charset=utf-8"});
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "oscr_contact_scrape.csv";
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });

  scrapeBtn.addEventListener('click', async () => {
    if (controller) controller.abort();
    controller = new AbortController();
    scrapeBtn.disabled = true;
    statusText.textContent = "Scraping...";

    const single = (singleEl.value || "").trim();
    const bulk = (bulkEl.value || "").trim();

    if (!single && !bulk) {
      appendLog("Please enter a single number or a list.");
      scrapeBtn.disabled = false;
      statusText.textContent = "";
      return;
    }

    const allNumbers = cleanNumbersClient(single, bulk);
    const toScrape = allNumbers.filter(n => !completedNumbers.has(n));

    if (!toScrape.length) {
      appendLog("All charities in the current input have already been processed.");
      statusText.textContent = "";
      scrapeBtn.disabled = false;
      return;
    }

    try {
      const path = (window.location && window.location.pathname) || "/";
      const apiBase = path.startsWith("/charity") ? "/charity" : "";
      const resp = await fetch(apiBase + "/api/scrape", {
        method: "POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({
          single: "",
          bulk: toScrape.join("\\n"),
        }),
        signal: controller.signal
      });

      if (!resp.ok) {
        appendLog("Server error: " + resp.status);
        statusText.textContent = "Error.";
        scrapeBtn.disabled = false;
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const {done, value} = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, {stream:true});
        const parts = buffer.split("\\n");
        buffer = parts.pop();

        for (const line of parts) {
          if (!line.trim()) continue;
          let obj;
          try { obj = JSON.parse(line); } catch { continue; }

          if (obj.type === "log") appendLog(obj.msg);
          if (obj.type === "result") {
            results.push(obj);
            if (obj.number) {
              completedNumbers.add(String(obj.number).toUpperCase());
            }
            addRow(obj.number, obj.website, obj.emails, obj.phones);
            downloadBtn.disabled = false; // allow CSV even on partial/failed runs
          }
          if (obj.type === "done") {
            appendLog("Done.");
            statusText.textContent = "Completed.";
            downloadBtn.disabled = (results.length === 0);
          }
        }
      }

    } catch (e) {
      appendLog("Stopped: " + e);
      statusText.textContent = "Stopped.";
      if (results.length > 0) {
        downloadBtn.disabled = false;
      }

      // Auto-populate remaining charities for easy resume
      const allNumbersNow = cleanNumbersClient(singleEl.value, bulkEl.value);
      if (allNumbersNow.length) {
        const remaining = allNumbersNow.filter(n => !completedNumbers.has(n));
        bulkEl.value = remaining.join("\\n");
        singleEl.value = "";
        if (remaining.length) {
          appendLog("You can click Scrape again to resume with " + remaining.length + " remaining charities.");
        } else {
          appendLog("All charities in the input appear to be completed.");
        }
      }
    } finally {
      scrapeBtn.disabled = false;
    }
  });
</script>
</body>
</html>
"""

# =========================
# Auth (optional)
# =========================
def _auth_required() -> bool:
    return bool(BASIC_AUTH_USER and BASIC_AUTH_PASS)

def _check_basic_auth() -> Optional[Response]:
    if not _auth_required():
        return None
    auth = request.authorization
    if not auth or auth.username != BASIC_AUTH_USER or auth.password != BASIC_AUTH_PASS:
        return Response("Unauthorized", 401, {"WWW-Authenticate": 'Basic realm="Login Required"'})
    return None

# =========================
# Guards / parsing
# =========================
def _clean_numbers(single: str, bulk: str) -> List[str]:
    single = (single or "").strip()
    bulk = (bulk or "").strip()
    if single:
        parts = [single]
    else:
        parts = [p.strip() for p in re.split(r"[\s,;]+", bulk) if p.strip()]
    out, seen = [], set()
    for p in parts:
        n = p.upper()
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out

def _root_domain(host: str) -> str:
  """
  Best-effort registrable base from a host.
  Examples:
    www.example.co.uk -> example.co.uk
    sub.example.com   -> example.com
  """
  host = (host or "").strip(".").lower()
  parts = [p for p in host.split(".") if p]
  if len(parts) < 2:
    return host
  two = ".".join(parts[-2:])
  # Common multi-level public suffixes
  multi_suffix = {"co.uk", "org.uk", "ac.uk", "gov.uk", "sch.uk", "com.au", "net.au", "org.au"}
  if two in multi_suffix:
    return ".".join(parts[-3:]) if len(parts) >= 3 else host
  return two

def _same_site_by_root(url: str, root_domain: str) -> bool:
  host = (urlparse(url).netloc or "").lower().strip(".")
  root_domain = (root_domain or "").lower().strip(".")
  return host == root_domain or host.endswith("." + root_domain)

def _ensure_https(url: str) -> str:
  try:
    p = urlparse(url)
    if (p.scheme or "").lower() == "http":
      return url.replace("http://", "https://", 1)
  except Exception:
    pass
  return url

def _stream(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")

# =========================
# HTTP GET with SSL fallback
# =========================
def _get_with_ssl_fallback(session: requests.Session, url: str, headers: Dict[str, str], timeout: int):
  """
  Try GET; on SSLError (e.g., hostname mismatch), attempt sensible fallbacks:
  1) If https and host starts with 'www.', try apex domain over https
  2) If https still fails, fall back to http

  Returns (response, used_url, fallback_label) where fallback_label is one of
  None | 'apex-https' | 'http-fallback'; if ultimately failing due to SSL, returns (None, None, 'ssl-error').
  """
  try:
    r = session.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    _srv_log(f"HTTP GET ok: {url} -> {r.status_code}")
    return r, url, None
  except SSLError as e:
    _srv_log(f"SSL error for {url}: {e}")
    p = urlparse(url)
    # Try apex domain over https if we're on https and host is www.*
    if (p.scheme or '').lower() == 'https' and (p.netloc or '').lower().startswith('www.'):
      apex = (p.netloc or '')[4:]
      alt_https_apex = p._replace(netloc=apex).geturl()
      try:
        r2 = session.get(alt_https_apex, headers=headers, timeout=timeout, allow_redirects=True)
        _srv_log(f"Fallback apex https ok: {alt_https_apex} -> {r2.status_code}")
        return r2, alt_https_apex, 'apex-https'
      except SSLError:
        _srv_log(f"Fallback apex https failed for {alt_https_apex}")
        pass
    # Fall back to http if initial was https
    if (p.scheme or '').lower() == 'https':
      alt_http = p._replace(scheme='http').geturl()
      try:
        r3 = session.get(alt_http, headers=headers, timeout=timeout, allow_redirects=True)
        _srv_log(f"HTTP fallback ok: {alt_http} -> {r3.status_code}")
        return r3, alt_http, 'http-fallback'
      except SSLError:
        _srv_log(f"HTTP fallback SSL failed for {alt_http}")
        return None, None, 'ssl-error'
    return None, None, 'ssl-error'

# =========================
# OSCR extraction
# =========================
def extract_website_url(oscr_html: str, base_url: str) -> Optional[str]:
    soup = BeautifulSoup(oscr_html, "html.parser")
    for row in soup.select("div.charitydetailrow.row"):
        title_el = row.select_one(".title")
        if not title_el:
            continue
        title_text = " ".join(title_el.get_text(" ", strip=True).split()).lower()
        if "website" in title_text:
            a = row.select_one("a[href]")
            if a and a.get("href"):
                return urljoin(base_url, a["href"].strip())
    # fallback
    tooltip_span = soup.select_one('span[data-bs-title*="link to its website" i]')
    if tooltip_span:
        row = tooltip_span.find_parent("div", class_="charitydetailrow")
        if row:
            a = row.select_one("a[href]")
            if a and a.get("href"):
                return urljoin(base_url, a["href"].strip())
    return None

# =========================
# Verification (streaming)
# =========================
 # Verification removed

# =========================
# Email / phone extraction
# =========================
EMAIL_RE = re.compile(r"(?i)\b[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}\b")
PHONE_CANDIDATE_RE = re.compile(r"(?x)(?:\+?\d{1,3}[\s\-\.()]*)?(?:\(?\d{2,5}\)?[\s\-\.()]*)?\d[\d\s\-\.()]{6,}\d")

def _normalize_email(e: str) -> Optional[str]:
    e = (e or "").strip().strip(".,;:()[]{}<>")
    e = re.sub(r"(?i)^mailto:", "", e).strip()
    e = e.split("?", 1)[0]
    if "@" not in e or len(e) > 254:
        return None
    return e.lower()

def _normalize_phone(p: str) -> Optional[str]:
  p = (p or "").strip()
  p = re.sub(r"(?i)^tel:", "", p).strip()
  plus = p.startswith("+")
  digits = re.sub(r"\D", "", p)
  if not (10 <= len(digits) <= 20):
    return None
  return ("+" + digits) if plus else digits

def extract_contacts_from_html(html: str) -> Tuple[Set[str], Set[str]]:
  soup = BeautifulSoup(html, "html.parser")
  text = soup.get_text(" ", strip=True)

  # Deobfuscate common email patterns in text (at/dot and spaced separators)
  def _deobfuscate_email_text(t: str) -> str:
    t2 = t
    t2 = re.sub(r"(?i)\s*(\[at\]|\(at\)|\bat\b)\s*", "@", t2)
    t2 = re.sub(r"(?i)\s*(\[dot\]|\(dot\)|\bdot\b)\s*", ".", t2)
    t2 = re.sub(r"\s*@\s*", "@", t2)
    t2 = re.sub(r"\s*\.\s*", ".", t2)
    return t2

  text_scan = _deobfuscate_email_text(text)

  emails: Set[str] = set()
  phones: Set[str] = set()

  # Site-specific obfuscation: decode NB Communication's data-uk-nb-obfuscate payloads
  for el in soup.select('[data-uk-nb-obfuscate]'):
    raw = (el.get('data-uk-nb-obfuscate') or '').strip()
    if not raw:
      continue
    payload = raw
    # Try base64 decode first; if it fails, treat as direct JSON
    try:
      payload = base64.b64decode(raw).decode('utf-8', 'ignore')
    except Exception:
      pass
    try:
      data = json.loads(payload)
    except Exception:
      data = None
    if not isinstance(data, dict):
      continue
    href_val = (data.get('href') or '').strip()
    text_val = (data.get('text') or '').strip()
    if href_val:
      scheme = urlparse(href_val).scheme.lower()
      if scheme == 'mailto' or href_val.lower().startswith('mailto:'):
        e = _normalize_email(href_val)
        if e:
          emails.add(e)
      elif scheme == 'tel' or href_val.lower().startswith('tel:'):
        p = _normalize_phone(href_val)
        if p:
          phones.add(p)
    if text_val:
      # The obfuscation payload's text may contain HTML fragments; strip tags
      # and extract any emails/phones from the resulting plain text.
      text_plain = BeautifulSoup(text_val, "html.parser").get_text(" ", strip=True)
      for m in EMAIL_RE.findall(text_plain):
        e = _normalize_email(m)
        if e:
          emails.add(e)
      for m in PHONE_CANDIDATE_RE.findall(text_plain):
        p = _normalize_phone(m)
        if p:
          phones.add(p)

  # Cloudflare email obfuscation decoding
  def _decode_cf_email(hexstr: str) -> Optional[str]:
    try:
      b = bytes.fromhex(hexstr)
      if not b:
        return None
      key = b[0]
      decoded = bytes([c ^ key for c in b[1:]])
      s = decoded.decode("utf-8", "ignore").strip()
      return _normalize_email(s)
    except Exception:
      return None

  # Decode spans with __cf_email__
  for span in soup.select('span.__cf_email__[data-cfemail]'):
    hexstr = (span.get('data-cfemail') or '').strip()
    em = _decode_cf_email(hexstr)
    if em:
      emails.add(em)

  # Decode anchors that use Cloudflare email-protection
  for a in soup.select('a[href^="/cdn-cgi/l/email-protection#"]'):
    href = (a.get('href') or '')
    if '#' in href:
      hexstr = href.split('#', 1)[1]
      em = _decode_cf_email(hexstr)
      if em:
        emails.add(em)

  # mailto and tel links (case-insensitive and robust)
  for a in soup.select('a[href]'):
    href = (a.get('href') or '').strip()
    if not href:
      continue
    href_lower = href.lower()
    # mailto:
    if href_lower.startswith('mailto:') or urlparse(href).scheme.lower() == 'mailto':
      e = _normalize_email(href)
      if e:
        emails.add(e)
      # also consider visible anchor text if it looks like an email
      text_email = _normalize_email(a.get_text(' ', strip=True))
      if text_email:
        emails.add(text_email)
      continue
    # tel:
    if href_lower.startswith('tel:') or urlparse(href).scheme.lower() == 'tel':
      p = _normalize_phone(href)
      if p:
        phones.add(p)
      continue

  # JSON-LD (structured data): extract email/telephone
  def _collect_from_json_ld(obj):
    try:
      if isinstance(obj, dict):
        for k, v in obj.items():
          kl = str(k).lower()
          if kl == 'email' and isinstance(v, str):
            e = _normalize_email(v)
            if e:
              emails.add(e)
          elif kl == 'telephone' and isinstance(v, str):
            p = _normalize_phone(v)
            if p:
              phones.add(p)
          else:
            _collect_from_json_ld(v)
      elif isinstance(obj, list):
        for it in obj:
          _collect_from_json_ld(it)
    except Exception:
      pass

  for script in soup.select('script[type="application/ld+json"]'):
    try:
      content = script.string or script.get_text() or ''
      content = content.strip()
      if not content:
        continue
      data = json.loads(content)
      _collect_from_json_ld(data)
    except Exception:
      continue

  for m in EMAIL_RE.findall(text_scan):
    e = _normalize_email(m)
    if e:
      emails.add(e)

  for m in PHONE_CANDIDATE_RE.findall(text):
    p = _normalize_phone(m)
    if p:
      phones.add(p)

  return emails, phones

def _looks_contactish(text: str, href: str) -> bool:
    t = (text or "").lower()
    h = (href or "").lower()
    return any(k in t for k in CONTACT_KEYWORDS) or any(k in h for k in CONTACT_KEYWORDS)

# =========================
# Crawl (streaming)
# =========================
def crawl_for_contacts_stream(
  session: requests.Session,
  start_url: str,
  root_domain: str,
  headers: Dict[str, str],
) -> Generator[bytes, None, Tuple[List[str], List[str]]]:
    # Use the scheme provided by OSCR; we'll handle SSL fallbacks dynamically

    visited: Set[str] = set()
    emails: Set[str] = set()
    phones: Set[str] = set()
    visited_contact_page = False
    consecutive_403 = 0

    q: Deque[Tuple[str, int]] = deque()
    q.append((start_url, 0))
    # Pre-seed common contact endpoints to improve hit rate
    try:
        _p = urlparse(start_url)
        _base = f"{_p.scheme}://{_p.netloc}"
        _contact_candidates = [
          "/contact/", "/contact-us/",
          "/contactus/", "/contact.html", "/contact-us.html",
        ]
        _primed = 0
        for _path in _contact_candidates:
            _u = urljoin(_base, _path)
            _u, _ = urldefrag(_u)
            if _u != start_url and _same_site_by_root(_u, root_domain):
                q.append((_u, 1))
                _primed += 1
        if _primed:
            yield _stream({"type": "log", "msg": f"    Primed {_primed} common contact URL(s)."})
    except Exception:
        pass

    fetched = 0

    while q and fetched < MAX_PAGES_PER_SITE:
        url, depth = q.popleft()
        if url in visited:
            continue
        visited.add(url)

        if not _same_site_by_root(url, root_domain):
            continue

        delay = random.uniform(*SLEEP_BETWEEN_REQUESTS)
        yield _stream({"type": "log", "msg": f"    Sleeping {delay:.1f}s..."})
        # Heartbeat during sleep to keep the stream active
        _end = time.time() + delay
        while True:
          _remaining = _end - time.time()
          if _remaining <= 0:
            break
          time.sleep(min(0.6, _remaining))
          # Emit NDJSON heartbeat to keep connection active
          yield _stream({"type": "hb"})

        yield _stream({"type": "log", "msg": f"    GET {url}"})
        _srv_log(f"Crawler GET start: {url} (depth={depth})")
        try:
          r, used_url, fb = _get_with_ssl_fallback(session, url, headers, REQUEST_TIMEOUT)
          if r is None:
            yield _stream({"type": "log", "msg": f"      -> SSL error (fallback failed). Skipping {url}"})
            _srv_log(f"Crawler skip due to SSL fallback failure: {url}")
            # Immediate heartbeat to keep connection alive after skip
            yield _stream({"type": "hb"})
            continue
          if fb == 'apex-https':
            yield _stream({"type": "log", "msg": f"      -> SSL hostname mismatch; using apex https: {used_url}"})
            _srv_log(f"Crawler using apex https: {used_url}")
          elif fb == 'http-fallback':
            yield _stream({"type": "log", "msg": f"      -> SSL error; using http fallback: {used_url}"})
            _srv_log(f"Crawler using http fallback: {used_url}")
          final_url = r.url
          if not _same_site_by_root(final_url, root_domain):
            yield _stream({"type": "log", "msg": f"      -> Redirect left site scope: {final_url} (skipping)"})
            _srv_log(f"Crawler redirect left scope: {final_url} (root={root_domain})")
            # Immediate heartbeat to keep connection alive after skip
            yield _stream({"type": "hb"})
            continue
          if 400 <= r.status_code < 500:
            if r.status_code == 400:
              yield _stream({"type": "log", "msg": "      -> HTTP 400 encountered. Skipping entire site."})
              _srv_log(f"Crawler bail site on 400 at {final_url}")
              return (sorted(emails), sorted(phones))
            elif r.status_code == 403:
              consecutive_403 += 1
              yield _stream({"type": "log", "msg": f"      -> HTTP 403 (skipping URL) [{consecutive_403}/{MAX_403_BEFORE_STOP}]"})
              _srv_log(f"Crawler 403 at {final_url} (count={consecutive_403})")
              if consecutive_403 >= MAX_403_BEFORE_STOP:
                yield _stream({"type": "log", "msg": "      -> Too many 403 responses. Stopping crawl for this site."})
                _srv_log(f"Crawler stop site due to 403 threshold at {final_url}")
                return (sorted(emails), sorted(phones))
              # Immediate heartbeat to keep connection alive after error skip
              yield _stream({"type": "hb"})
              continue
            else:
              # For 404 and other non-403 4xx, skip only this URL
              yield _stream({"type": "log", "msg": f"      -> HTTP {r.status_code} (client error). Skipping URL"})
              _srv_log(f"Crawler client error {r.status_code} at {final_url} (skip URL)")
              # Immediate heartbeat to keep connection alive after error skip
              yield _stream({"type": "hb"})
              continue
          elif r.status_code >= 500:
            yield _stream({"type": "log", "msg": f"      -> HTTP {r.status_code} (server error). Skipping URL"})
            _srv_log(f"Crawler server error {r.status_code} at {final_url} (skip URL)")
            # Immediate heartbeat to keep connection alive after error skip
            yield _stream({"type": "hb"})
            continue

          fetched += 1
          consecutive_403 = 0
          _srv_log(f"Crawler fetched OK: {final_url} (status={r.status_code})")
          # Mark if the current fetched page looks like a contact page
          visited_contact_page = visited_contact_page or _looks_contactish("", final_url)
          page_emails, page_phones = extract_contacts_from_html(r.text)
          if page_emails:
            yield _stream({"type": "log", "msg": f"      -> Found {len(page_emails)} email(s) on page"})
          if page_phones:
            yield _stream({"type": "log", "msg": f"      -> Found {len(page_phones)} phone(s) on page"})
          emails |= page_emails
          phones |= page_phones

          # Early-stop: once we've visited a contact page and found at least
          # one email and one phone, stop crawling further.
          if visited_contact_page and emails and phones:
            yield _stream({"type": "log", "msg": "      -> Contact page + email + phone found. Stopping early."})
            return (sorted(emails), sorted(phones))

          if depth < MAX_DEPTH:
            soup = BeautifulSoup(r.text, "html.parser")
            for a in soup.select("a[href]"):
              href = (a.get("href") or "").strip()
              if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                continue
              if href.lower().startswith(("mailto:", "tel:")):
                continue

              abs_url = urljoin(final_url, href)
              abs_url, _ = urldefrag(abs_url)

              if not _same_site_by_root(abs_url, root_domain):
                continue

              link_text = a.get_text(" ", strip=True)
              if _looks_contactish(link_text, abs_url):
                q.append((abs_url, depth + 1))

        except RequestException as e:
          msg = str(e)
          if isinstance(e, ConnectionError) and (
            'NameResolutionError' in msg or 'Failed to resolve' in msg or 'Name or service not known' in msg
          ):
            yield _stream({"type": "log", "msg": "      -> Hostname unreachable (DNS). Skipping entire site."})
            _srv_log(f"Crawler DNS unreachable at {url}: {e}")
            return (sorted(emails), sorted(phones))
          yield _stream({"type": "log", "msg": f"      -> Request error: {e} (skipping URL)"})
          _srv_log(f"Crawler request error at {url}: {e}")
          # Immediate heartbeat to keep connection alive after exception handling
          yield _stream({"type": "hb"})
          continue
        except Exception as e:
          yield _stream({"type": "log", "msg": f"      -> Error: {e} (skipping URL)"})
          _srv_log(f"Crawler unexpected error at {url}: {e}")
          # Immediate heartbeat to keep connection alive after exception handling
          yield _stream({"type": "hb"})
          continue

    return (sorted(emails), sorted(phones))

# =========================
# Routes
# =========================
@app.get("/")
def home():
    auth = _check_basic_auth()
    if auth:
        return auth
    return render_template_string(PAGE, max_pages=MAX_PAGES_PER_SITE, max_depth=MAX_DEPTH)

@app.post("/api/scrape")
def api_scrape():
    auth = _check_basic_auth()
    if auth:
        return auth

    data = request.get_json(force=True, silent=True) or {}
    numbers = _clean_numbers(data.get("single") or "", data.get("bulk") or "")
    if not numbers:
        return Response(_stream({"type": "log", "msg": "No numbers provided."}), status=400)

    def generate() -> Iterable[bytes]:
      _srv_log(f"Stream start: processing {len(numbers)} number(s)")
      session = requests.Session()
      headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0 Safari/537.36"
            )
        }

      try:
        # Force the browser/proxy to start showing output immediately
        yield _stream({"type": "log", "msg": "Stream opened (heartbeat)."})
        yield _stream({"type": "log", "msg": f"Starting scrape for {len(numbers)} number(s)."})
        yield b"\n"  # tiny extra flush hint

        # verification removed

        for idx, num in enumerate(numbers, start=1):
          oscr_url = f"{BASE_OSCR_URL}{num}"
          _srv_log(f"Charity {idx}/{len(numbers)}: {num} -> {oscr_url}")
          yield _stream({"type": "log", "msg": f"[{idx}/{len(numbers)}] OSCR fetch: {oscr_url}"})

          website = "N/A"
          emails: List[str] = []
          phones: List[str] = []

          try:
            r = session.get(oscr_url, headers=headers, timeout=REQUEST_TIMEOUT)
            _srv_log(f"OSCR GET status: {r.status_code} for {oscr_url}")
            if r.status_code >= 400:
              yield _stream({"type": "log", "msg": f"  -> OSCR HTTP {r.status_code}. Website=N/A"})
            else:
              found = extract_website_url(r.text, base_url=oscr_url)
              website = found or "N/A"
              _srv_log(f"Resolved website: {website}")
              yield _stream({"type": "log", "msg": f"  -> Website: {website}"})
          except Exception as e:
            _srv_log(f"OSCR fetch error for {oscr_url}: {e}")
            yield _stream({"type": "log", "msg": f"  -> OSCR error: {e}. Website=N/A"})
                
          # crawl within same site (derived root domain)
          if website != "N/A":
            try:
              host = (urlparse(website).netloc or "").lower()
              root = _root_domain(host)
              _srv_log(f"Crawl start: website={website}, root={root}")
              yield _stream({"type": "log", "msg": f"  -> Crawling site (max {MAX_PAGES_PER_SITE} pages, depth {MAX_DEPTH}) within {root}..."})
              emails, phones = (yield from crawl_for_contacts_stream(session, website, root, headers))
              _srv_log(f"Crawl done: emails={len(emails)}, phones={len(phones)} for {website}")
              yield _stream({"type": "log", "msg": f"  -> Crawl done. Emails={len(emails)}, Phones={len(phones)}"})
            except Exception as e:
              _srv_log(f"Crawl exception for {website}: {e}")
              yield _stream({"type": "log", "msg": f"  -> Crawl error: {e}"})

          yield _stream({
            "type": "result",
            "number": num,
            "website": website,
            "emails": emails,
            "phones": phones,
          })

          if idx < len(numbers):
            delay = random.uniform(*SLEEP_BETWEEN_CHARITIES)
            _srv_log(f"Inter-charity sleep {delay:.1f}s (idx={idx})")
            yield _stream({"type": "log", "msg": f"Sleeping {delay:.1f}s between charities..."})
            # Heartbeat during inter-charity sleep to prevent client timeouts
            _end2 = time.time() + delay
            while True:
              _remaining2 = _end2 - time.time()
              if _remaining2 <= 0:
                break
              time.sleep(min(0.6, _remaining2))
              # NDJSON heartbeat
              yield _stream({"type": "hb"})

        yield _stream({"type": "done"})
      except GeneratorExit:
        _srv_log("Stream aborted: client disconnected during streaming")
        raise
      except Exception as e:
        _srv_log(f"Stream generator error: {e}")
        raise
      finally:
        _srv_log("Stream end")

    return Response(
        generate(),
        headers={
            "Content-Type": "application/x-ndjson; charset=utf-8",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
        },
        direct_passthrough=True,
    )

@app.route("/robots.txt", methods=["GET", "HEAD"])
def robots_txt():
    try:
        base_dir = os.path.dirname(__file__)
        file_path = os.path.join(base_dir, "robots.txt")
        if os.path.exists(file_path):
            # Serve the physical file if present (works well behind proxies)
            return send_from_directory(base_dir, "robots.txt", mimetype="text/plain")

        # Fallback to env-provided content or safe default
        content = os.environ.get("ROBOTS_TXT", "User-agent: *\nDisallow:\n")
        return Response(
            content,
            headers={
                "Content-Type": "text/plain; charset=utf-8",
                "Cache-Control": "public, max-age=600",
            },
        )
    except Exception:
        return Response(
            "User-agent: *\nDisallow:\n",
            headers={"Content-Type": "text/plain; charset=utf-8"},
        )

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
