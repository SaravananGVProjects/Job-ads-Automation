#!/usr/bin/env python3
"""
Daily digest of Cloud / DevOps / SRE / Platform jobs in the UK, Finland, Netherlands,
Germany, Ireland, Denmark and New Zealand that are either (a) explicitly visa/relocation-friendly
or (b) posted by an employer that is on an OFFICIAL sponsor list:

    UK  Home Office Register of Licensed Sponsors (Skilled Worker, A-rated)
    NL  IND public register of recognised sponsors (Work)
    IE  DETE "employment permits issued to companies" list
    DK  SIRI Fast-track certified companies (the "accelerated" employer list)
    NZ  Immigration NZ accredited employers (single-lookup only, so you maintain
        accredited_employers_nz.txt yourself)

Job sources
    Arbeitnow API, EuropeVisaJobs, Adzuna API (GB/NL/DE/NZ, optional),
    direct company career boards via Greenhouse / Lever / Ashby (ats_boards.json),
    and generic HTML job boards configured in job_boards.json (FI/NL/IE/NZ/DK).

Env: GMAIL_TOKEN_JSON, TO_EMAIL, ADZUNA_APP_ID, ADZUNA_APP_KEY (optional)
     MAX_AGE_DAYS=14  SEND_EMPTY=1  TARGET_COUNTRIES=GB,FI,NL,DE,IE,DK,NZ  MAX_CHECK=15
Flag: --dry-run  (write digest_preview.html, send nothing)
"""
import base64
import csv
import html
import io
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SUBJECT = "Job ads Automation"
TO_EMAIL = os.environ.get("TO_EMAIL") or "saravagv@gmail.com"
ADZUNA_ID = os.environ.get("ADZUNA_APP_ID")
ADZUNA_KEY = os.environ.get("ADZUNA_APP_KEY")
MAX_AGE_DAYS = int(os.environ.get("MAX_AGE_DAYS") or 14)
SEND_EMPTY = (os.environ.get("SEND_EMPTY") or "1") == "1"
MAX_CHECK = int(os.environ.get("MAX_CHECK") or 15)
TARGET = set((os.environ.get("TARGET_COUNTRIES") or "GB,FI,NL,DE,IE,DK,NZ").upper().split(","))

HERE = Path(__file__).parent
SEEN_FILE = HERE / "seen.json"
UA = {"User-Agent": "Mozilla/5.0 (personal job digest script)"}
NOW = datetime.now(timezone.utc)
CUTOFF = NOW - timedelta(days=MAX_AGE_DAYS)
INZ_CHECK = ("https://www.immigration.govt.nz/new-zealand-visas/preparing-a-visa-application/"
             "working-in-nz/check-if-an-employer-is-accredited")

TITLE_INCLUDE = re.compile(
    r"dev\s?-?ops|\(dev\)\s?ops|\bsre\b|site reliability|platform engineer|cloud|"
    r"infrastructure engineer|kubernetes|terraform|devsecops|sysops|release engineer", re.I)
TITLE_EXCLUDE = re.compile(
    r"sales|account executive|recruit|product manager|designer|marketing|counsel|"
    r"data scientist|analyst|pre-?sales|solutions engineer", re.I)
POS = re.compile(
    r"visa sponsor\w*|sponsor\w*[^.]{0,30}visa|we sponsor|can sponsor|visa support|"
    r"visa assistance|visa services|relocation (?:support|package|assistance|bonus|budget|help)|"
    r"relocat\w+ (?:and|&) visa|work permit support|blue card|\baewv\b|accredited employer",
    re.I)
NEG = re.compile(
    r"(?:cannot|can't|unable to|not able to|won't|will not|do not|don't|does not|doesn't|not)"
    r"\s+(?:offer|provide|support|sponsor|consider)\w*\s+(?:\w+\s+){0,2}"
    r"(?:visa|sponsorship|relocation)|no (?:visa )?sponsorship|"
    r"sponsorship is not (?:available|offered)|without (?:visa )?sponsorship|"
    r"must (?:already )?have the right to work", re.I)

COUNTRY_RX = {
    "GB": r"\b(united kingdom|uk|england|scotland|wales|northern ireland|london|manchester|"
          r"edinburgh|bristol|leeds|birmingham|glasgow|belfast|oxford|cardiff|sheffield)\b",
    "FI": r"\b(finland|suomi|helsinki|espoo|tampere|turku|oulu|vantaa)\b",
    "NL": r"\b(netherlands|nederland|amsterdam|rotterdam|utrecht|eindhoven|the hague|den haag|"
          r"delft|leiden|groningen|breda|nl)\b",
    "DE": r"\b(germany|deutschland|berlin|munich|münchen|hamburg|cologne|köln|frankfurt|"
          r"düsseldorf|stuttgart|leipzig|dresden|nuremberg|bonn)\b",
    "IE": r"\b(republic of ireland|ireland|dublin|cork|galway|limerick)\b",
    "DK": r"\b(denmark|danmark|copenhagen|københavn|aarhus|odense|aalborg)\b",
    "NZ": r"\b(new zealand|nz|auckland|wellington|christchurch|dunedin|queenstown)\b",
}
COUNTRY_RX = {k: re.compile(v, re.I) for k, v in COUNTRY_RX.items()}
REGISTER_LABEL = {
    "GB": "UK Home Office sponsor register",
    "FI": "Finnish employer (no public register loader in this script)",
    "NL": "Dutch IND recognised-sponsor register",
    "IE": "Irish DETE permits-issued list",
    "DK": "Danish SIRI Fast-track certified list",
    "NZ": "your INZ-checked list (accredited_employers_nz.txt)",
}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


class SkipSource(Exception):
    pass


# ---------------------------------------------------------------- helpers
def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def strip_html(raw):
    return clean(BeautifulSoup(raw or "", "html.parser").get_text(" "))


def snippet(text, match, pad=90):
    s, e = max(0, match.start() - pad), min(len(text), match.end() + pad)
    return ("..." if s else "") + clean(text[s:e]) + ("..." if e < len(text) else "")


def relevant_title(title):
    return bool(TITLE_INCLUDE.search(title)) and not TITLE_EXCLUDE.search(title)


def country_of(text):
    for cc, rx in COUNTRY_RX.items():
        if rx.search(text or ""):
            return cc
    return None


def parse_iso(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)
    except Exception:
        return None


def parse_day_month(text):
    found = None
    for m in re.finditer(
            r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
            r"(?:\s+(\d{4}))?", text, re.I):
        found = m
    if not found:
        return None
    day, mon = int(found.group(1)), MONTHS[found.group(2)[:3].lower()]
    year = int(found.group(3)) if found.group(3) else NOW.year
    try:
        d = datetime(year, mon, day, tzinfo=timezone.utc)
    except ValueError:
        return None
    return d.replace(year=d.year - 1) if d > NOW + timedelta(days=1) else d


def get(url, **kw):
    kw.setdefault("headers", UA)
    kw.setdefault("timeout", 60)
    r = requests.get(url, **kw)
    r.raise_for_status()
    return r


# ---------------------------------------------------------------- official registers
SUFFIX = {"limited", "ltd", "plc", "llp", "llc", "inc", "incorporated", "corp", "corporation",
          "gmbh", "ag", "se", "bv", "nv", "as", "aps", "sa", "uc", "unlimited", "company", "co",
          "holding", "holdings", "the", "and", "uk", "europe", "ireland", "netherlands",
          "denmark", "deutschland", "germany", "emea", "international", "b", "v", "n", "o", "y",
          "a", "p", "services", "technologies", "technology"}


def norm_tokens(name):
    s = re.sub(r"[^\w\s]", " ", (name or "").lower().replace("&", " and "))
    return tuple(t for t in s.split() if t not in SUFFIX)


def build_index(names):
    idx = {}
    for n in names:
        toks = norm_tokens(n)
        if toks:
            idx.setdefault(toks[0], []).append((toks, n))
    return idx


def load_uk():
    page = get("https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers").text
    m = re.search(r"https://assets\.publishing\.service\.gov\.uk/media/[^\"'<> ]+"
                  r"Worker_and_Temporary_Worker[^\"'<> ]*\.csv", page)
    if not m:
        raise ValueError("register CSV link not found on gov.uk page")
    raw = get(m.group(0), timeout=180).content.decode("utf-8-sig", errors="replace")
    names = set()
    for row in csv.DictReader(io.StringIO(raw)):
        row = {(k or "").strip().lower(): (v or "") for k, v in row.items()}
        if "skilled worker" in row.get("route", "").lower() and \
                "a rating" in row.get("type & rating", "").lower():
            names.add(row.get("organisation name", "").strip())
    return names


def table_names(url):
    soup = BeautifulSoup(get(url).text, "html.parser")
    names = set()
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        if tds and clean(tds[0].get_text()):
            names.add(clean(tds[0].get_text()))
    return names


def load_nl():
    return table_names("https://ind.nl/en/public-register-recognised-sponsors/public-register-work")


def load_dk():
    return table_names("https://www.nyidanmark.dk/en-GB/Words-and-concepts/SIRI/Certified-companies")


def load_ie():
    import openpyxl
    base = ("https://www.gov.ie/en/department-of-enterprise-tourism-and-employment/"
            f"publications/employment-permit-statistics-{NOW.year}")
    soup = BeautifulSoup(get(base).text, "html.parser")
    link = None
    for a in soup.find_all("a", href=True):
        label = (a.get_text(" ") + " " + a["href"]).lower()
        if ".xlsx" in a["href"].lower() and "compan" in label:
            link = urljoin(base, a["href"])
            break
    if not link:
        raise ValueError("companies .xlsx link not found on gov.ie page")
    wb = openpyxl.load_workbook(io.BytesIO(get(link, timeout=180).content),
                                read_only=True, data_only=True)
    names = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            v = row[0] if row else None
            if isinstance(v, str) and len(v.strip()) > 2 and \
                    not re.search(r"^(employer|company|total|month|name)", v.strip(), re.I):
                names.add(v.strip())
    return names


def load_nz():
    f = HERE / "accredited_employers_nz.txt"
    if not f.exists():
        return set()
    return {ln.strip() for ln in f.read_text().splitlines()
            if ln.strip() and not ln.startswith("#")}


LOADERS = {"GB": load_uk, "NL": load_nl, "IE": load_ie, "DK": load_dk, "NZ": load_nz}


class Registers:
    def __init__(self):
        self.idx, self.status = {}, {}

    def index(self, cc):
        if cc not in LOADERS:
            return None
        if cc not in self.idx:
            try:
                names = LOADERS[cc]()
                if cc != "NZ" and len(names) < 50:
                    raise ValueError(f"only {len(names)} names parsed - page layout changed?")
                self.idx[cc] = build_index(names)
                self.status[cc] = f"{cc} register: {len(names)} employers loaded"
            except Exception as exc:
                self.idx[cc] = None
                self.status[cc] = f"{cc} register: ERROR - {type(exc).__name__}: {exc}"
        return self.idx[cc]

    def check(self, company, cc):
        idx = self.index(cc)
        toks = norm_tokens(company)
        if not idx or not toks or len(toks[0]) < 3:
            return None
        for cand, orig in idx.get(toks[0], []):
            if cand[:len(toks)] == toks:
                return orig
        return None


def assess(title, text, company, cc, regs):
    blob = f"{title} {text}"
    if NEG.search(blob):
        return None
    pos = POS.search(blob)
    if pos:
        return "Confirmed", "Posting says: " + snippet(blob, pos)
    hit = regs.check(company, cc) if cc in LOADERS else None
    if hit:
        return ("Verified employer",
                f"Employer matches {REGISTER_LABEL[cc]}: \"{hit}\". The posting itself doesn't "
                f"mention visas - confirm with the recruiter")
    if cc == "NZ":
        return ("Check", "NZ jobs need an accredited employer (AEWV). Employer not in your "
                         f"checked list - look it up: {INZ_CHECK}")
    return None


def mk(jid, title, company, location, dt, level, note, url, source):
    return {"id": jid, "title": title, "company": company or "n/a", "location": location,
            "posted": dt.strftime("%d %b %Y"), "dt": dt.isoformat(), "level": level,
            "note": note, "url": url, "source": source}


# ---------------------------------------------------------------- source 1: Arbeitnow
def fetch_arbeitnow(regs):
    jobs = []
    for page in range(1, 8):
        r = get("https://www.arbeitnow.com/api/job-board-api",
                params={"page": page, "visa_sponsorship": "true"}, timeout=30)
        data = r.json().get("data", [])
        if not data:
            break
        all_old = True
        for j in data:
            created = datetime.fromtimestamp(j.get("created_at") or 0, tz=timezone.utc)
            if created < CUTOFF:
                continue
            all_old = False
            title = clean(j.get("title"))
            if not relevant_title(title):
                continue
            res = assess(title, strip_html(j.get("description")), j.get("company_name"), "DE", regs)
            if res and res[0] == "Confirmed":
                jobs.append(mk(j.get("url") or j.get("slug"), title, clean(j.get("company_name")),
                               clean(j.get("location")) or "Germany", created, *res,
                               j.get("url"), "Arbeitnow"))
        if all_old:
            break
    return jobs, ""


# ---------------------------------------------------------------- source 2: EuropeVisaJobs
EVJ_PAGES = ["https://europevisajobs.com/"] + [
    f"https://europevisajobs.com/jobs-in/{c}/"
    for c in ("united-kingdom", "netherlands", "germany", "ireland", "denmark")]
REGISTER_LINE = re.compile(
    r"^(UK Home Office register|Dutch IND register|Irish DETE permits list|Danish SIRI list|"
    r"[A-Za-z ]+ register|[A-Za-z ]+ list):\s*(.+)$")
COUNTRY_LINE = re.compile(
    r"((?:[A-Z][\w.'’ -]+,\s*)?(?:United Kingdom|Netherlands|Germany|Ireland|Finland|Spain|France|"
    r"Denmark|Switzerland|Norway|Sweden|Austria|Portugal|Italy)(?: or remote)?)")


def card_for(anchor):
    node = anchor
    for _ in range(6):
        node = node.parent
        if node is None:
            break
        if re.search(r"confidence", node.get_text(" "), re.I):
            return node
    return anchor.parent


def fetch_evj(regs):
    jobs, seen_urls = [], set()
    for page_url in EVJ_PAGES:
        soup = BeautifulSoup(get(page_url, timeout=30).text, "html.parser")
        for a in soup.find_all("a", href=True):
            if not re.search(r"/jobs/[a-z0-9-]+/?$", a["href"]):
                continue
            url, title = urljoin(page_url, a["href"]), clean(a.get_text(" "))
            if url in seen_urls or not title or not relevant_title(title):
                continue
            seen_urls.add(url)
            card = card_for(a)
            lines = [clean(x) for x in card.get_text("\n").split("\n") if clean(x)]
            joined = " ".join(lines)
            posted = parse_day_month(joined)
            if not posted or posted < CUTOFF:
                continue
            q = re.search(r'["“]([^"”]{15,300})["”]', joined)
            quote = q.group(1) if q else ""
            if quote and NEG.search(quote):
                continue
            label = entity = ""
            for ln in lines:
                m = REGISTER_LINE.match(ln)
                if m:
                    label, entity = m.group(1), m.group(2)
                    break
            company = entity
            if not company:
                img = card.find("img", src=True)
                if img:
                    company = Path(img["src"]).stem.replace("-", " ").title()
            loc = next((m.group(1) for m in (COUNTRY_LINE.fullmatch(ln) for ln in lines) if m), "Europe")
            if quote:
                level, note = "Confirmed", "Posting says: " + quote
            elif label:
                level, note = ("Verified employer",
                               f"Employer is on the {label.replace(' register', '')} official list "
                               f"(per EuropeVisaJobs); posting itself doesn't mention visas")
            else:
                continue
            jobs.append(mk(url, title, company, loc, posted, level, note, url, "EuropeVisaJobs"))
    return jobs, ""


# ---------------------------------------------------------------- source 3: Adzuna
ADZUNA_QUERIES = ["devops engineer", "site reliability engineer", "cloud engineer",
                  "platform engineer", "kubernetes engineer", "azure devops"]


def fetch_adzuna(regs):
    if not (ADZUNA_ID and ADZUNA_KEY):
        raise SkipSource("skipped - add ADZUNA_APP_ID / ADZUNA_APP_KEY secrets (free at developer.adzuna.com)")
    jobs = []
    for adz in [c for c in ("gb", "nl", "de", "nz") if c.upper() in TARGET]:
        cc = adz.upper()
        for q in ADZUNA_QUERIES:
            r = get(f"https://api.adzuna.com/v1/api/jobs/{adz}/search/1", timeout=30, params={
                "app_id": ADZUNA_ID, "app_key": ADZUNA_KEY, "what": q, "results_per_page": 50,
                "max_days_old": MAX_AGE_DAYS, "sort_by": "date", "content-type": "application/json"})
            for j in r.json().get("results", []):
                title = strip_html(j.get("title"))
                dt = parse_iso(j.get("created"))
                if not dt or dt < CUTOFF or not relevant_title(title):
                    continue
                company = clean((j.get("company") or {}).get("display_name"))
                loc = clean((j.get("location") or {}).get("display_name"))
                res = assess(title, strip_html(j.get("description")), company, cc, regs)
                if res:
                    jobs.append(mk(f"adzuna-{j.get('id')}", title, company, f"{loc} ({cc})", dt,
                                   *res, j.get("redirect_url"), "Adzuna"))
    return jobs, ""


# ---------------------------------------------------------------- source 4: direct company boards
def ats_greenhouse(token):
    for j in get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs",
                 params={"content": "true"}, timeout=30).json().get("jobs", []):
        yield (str(j.get("id")), j.get("title"), (j.get("location") or {}).get("name", ""),
               parse_iso(j.get("updated_at")), j.get("absolute_url"),
               strip_html(html.unescape(j.get("content") or "")))


def ats_lever(token):
    last = None
    for host in ("api.lever.co", "api.eu.lever.co"):
        try:
            data = get(f"https://{host}/v0/postings/{token}", params={"mode": "json"}, timeout=30).json()
            break
        except requests.HTTPError as exc:
            last, data = exc, None
    if data is None:
        raise last
    for j in data:
        cats = j.get("categories") or {}
        loc = ", ".join([cats.get("location") or ""] + list(cats.get("allLocations") or []))
        ts = j.get("createdAt")
        dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc) if ts else None
        yield (j.get("id"), j.get("text"), loc, dt, j.get("hostedUrl"),
               clean((j.get("descriptionPlain") or "") + " " + (j.get("additionalPlain") or "")))


def ats_ashby(token):
    data = get(f"https://api.ashbyhq.com/posting-api/job-board/{token}", timeout=30).json()
    for j in data.get("jobs", []):
        yield (j.get("id"), j.get("title"), j.get("location") or "", parse_iso(j.get("publishedAt")),
               j.get("jobUrl") or j.get("applyUrl"), clean(j.get("descriptionPlain")))


ATS = {"greenhouse": ats_greenhouse, "lever": ats_lever, "ashby": ats_ashby}


def fetch_ats(regs):
    cfg = json.loads((HERE / "ats_boards.json").read_text())
    jobs, ok, missing = [], 0, []
    for kind, boards in cfg.items():
        if kind not in ATS:
            continue
        for b in boards:
            try:
                rows = list(ATS[kind](b["token"]))
            except Exception:
                missing.append(f"{kind}/{b['token']}")
                continue
            ok += 1
            for jid, title, loc, dt, url, text in rows:
                title = clean(title)
                if not dt or dt < CUTOFF or not relevant_title(title):
                    continue
                cc = country_of(loc)
                if cc not in TARGET:
                    continue
                res = assess(title, text, b["name"], cc, regs)
                if res:
                    jobs.append(mk(url or f"{kind}-{jid}", title, b["name"], f"{clean(loc)} ({cc})",
                                   dt, *res, url, f"{b['name']} careers"))
    note = f"{ok} boards read"
    if missing:
        note += f"; boards not found (fix or delete in ats_boards.json): {', '.join(missing)}"
    return jobs, note


# ---------------------------------------------------------------- source 5: generic job boards (job_boards.json)
def fetch_boards(regs):
    cfg_path = HERE / "job_boards.json"
    if not cfg_path.exists():
        raise SkipSource("job_boards.json not found")
    cfg = json.loads(cfg_path.read_text())
    jobs, ok, failed = [], 0, []
    for cc, boards in cfg.items():
        if cc.upper() not in TARGET:
            continue
        for b in boards:
            name, url = b["name"], b["url"]
            try:
                soup = BeautifulSoup(get(url, timeout=30).text, "html.parser")
                items = soup.select(b.get("item", "a"))
                count_before = len(jobs)
                seen_hrefs = set()
                for a in items[:40]:
                    href = a.get("href") or ""
                    if not href or href in seen_hrefs:
                        continue
                    seen_hrefs.add(href)
                    full_url = urljoin(url, href)
                    title = clean(a.get_text(" "))
                    if not title:
                        continue
                    if not relevant_title(title):
                        continue
                    # Board pages rarely expose dates in list view; assume recent
                    dt = NOW
                    res = assess(title, title, name, cc, regs)
                    if res:
                        jobs.append(mk(full_url, title, name, cc, dt, *res, full_url, name))
                ok += 1
            except Exception:
                failed.append(name)
    note = f"{ok} boards scraped"
    if failed:
        note += f"; failed/blocked: {', '.join(failed[:8])}"
    return jobs, note


SOURCES = [("Arbeitnow", fetch_arbeitnow), ("EuropeVisaJobs", fetch_evj),
           ("Adzuna", fetch_adzuna), ("Company career boards", fetch_ats),
           ("Job boards", fetch_boards)]


# ---------------------------------------------------------------- email
LEVEL_ORDER = {"Confirmed": 0, "Verified employer": 1, "Check": 2}


def build_email(jobs, status):
    jobs = sorted(jobs, key=lambda j: j["dt"], reverse=True)
    jobs = sorted(jobs, key=lambda j: LEVEL_ORDER[j["level"]])
    rows = "".join(
        "<tr>"
        f"<td><a href='{html.escape(j['url'] or '')}'>{html.escape(j['title'])}</a></td>"
        f"<td>{html.escape(j['company'])}</td><td>{html.escape(j['location'])}</td>"
        f"<td>{html.escape(j['posted'])}</td>"
        f"<td><b>{j['level']}</b>: {html.escape(j['note'])}</td>"
        f"<td><a href='{html.escape(j['url'] or '')}'>{html.escape(j['source'])}</a></td></tr>"
        for j in jobs)
    table = ("<table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse;"
             "font-family:Arial;font-size:13px'><tr style='background:#eee'><th>Role</th>"
             "<th>Company</th><th>Location</th><th>Posted</th><th>Visa/relocation note</th>"
             f"<th>Source</th></tr>{rows}</table>") if rows else "<p>No new matching roles today.</p>"
    foot = "<br>".join(html.escape(s) for s in status)
    body = (f"<p>{len(jobs)} new role(s) (last {MAX_AGE_DAYS} days).</p>{table}"
            "<p style='font-size:12px;color:#555'><b>Confirmed</b> = the job text mentions visa/"
            "relocation. <b>Verified employer</b> = employer name found on an official sponsor list "
            "(name match - confirm with the recruiter). <b>Check</b> = NZ job; check the "
            "employer's accreditation yourself.</p>"
            f"<p style='font-size:12px;color:#555'>{foot}</p>")
    plain = "\n".join(f"[{j['level']}] {j['title']} | {j['company']} | {j['location']} | "
                      f"{j['posted']}\n  {j['note']}\n  {j['url']}" for j in jobs) \
        or "No new matching roles today."
    return plain + "\n\n" + "\n".join(status), body


# ---------------------------------------------------------------- Gmail API send
SCOPES = ["https://www.googleapis.com/auth/gmail.send"]


def get_gmail_service():
    creds = None
    token_json = os.environ.get("GMAIL_TOKEN_JSON")
    if token_json:
        creds = Credentials.from_authorized_user_info(json.loads(token_json), SCOPES)
    elif (HERE / "token.json").exists():
        creds = Credentials.from_authorized_user_file(str(HERE / "token.json"), SCOPES)

    if not creds:
        raise RuntimeError(
            "No Gmail credentials found. Set GMAIL_TOKEN_JSON secret or place token.json next to script."
        )

    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            if not token_json:
                (HERE / "token.json").write_text(creds.to_json())
        else:
            raise RuntimeError(
                "Gmail token is invalid and has no refresh_token. Re-run local_auth.py and update GMAIL_TOKEN_JSON."
            )

    return build("gmail", "v1", credentials=creds)


def send(plain, body):
    service = get_gmail_service()
    msg = EmailMessage()
    msg["Subject"] = SUBJECT
    msg["To"] = TO_EMAIL
    msg.set_content(plain)
    msg.add_alternative(body, subtype="html")
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    service.users().messages().send(userId="me", body={"raw": raw}).execute()
    print("Email successfully sent to:", TO_EMAIL)


def main():
    dry = "--dry-run" in sys.argv
    seen = set(json.loads(SEEN_FILE.read_text())) if SEEN_FILE.exists() else set()
    regs, found, status = Registers(), [], []
    for name, fn in SOURCES:
        try:
            got, note = fn(regs)
            found += got
            status.append(f"{name}: {len(got)} role(s)" + (f" ({note})" if note else ""))
        except SkipSource as exc:
            status.append(f"{name}: {exc}")
        except Exception as exc:
            status.append(f"{name}: ERROR - {type(exc).__name__}: {exc}")
    status += [regs.status[k] for k in sorted(regs.status)]

    new = {}
    for j in found:
        if j["id"] and j["id"] not in seen:
            new.setdefault(j["id"], j)
    jobs = list(new.values())
    checks = sorted([j for j in jobs if j["level"] == "Check"], key=lambda j: j["dt"], reverse=True)
    emailed = [j for j in jobs if j["level"] != "Check"] + checks[:MAX_CHECK]
    if len(checks) > MAX_CHECK:
        status.append(f"{len(checks) - MAX_CHECK} more NZ 'Check' roles held back for tomorrow")

    plain, body = build_email(emailed, status)
    if dry:
        (HERE / "digest_preview.html").write_text(body)
        print(plain)
        return

    if not (os.environ.get("GMAIL_TOKEN_JSON") or (HERE / "token.json").exists()):
        sys.exit("GMAIL_TOKEN_JSON not set and token.json not found")

    if emailed or SEND_EMPTY or any("ERROR" in s for s in status):
        send(plain, body)

    seen.update(j["id"] for j in emailed)
    SEEN_FILE.write_text(json.dumps(sorted(seen)[-8000:], indent=1))
    print(f"Sent digest with {len(emailed)} new role(s).")


if __name__ == "__main__":
    main()