# Job ads Automation - daily email digest (v2)

One email a day, subject **Job ads Automation**, to saravagv@gmail.com with new Cloud / DevOps /
SRE / Platform roles in the UK, Netherlands, Germany, Ireland, Denmark and New Zealand
(plus other EU countries through EuropeVisaJobs). Runs free on GitHub Actions at 08:00 India time.

## What goes into the email
| Tier | Meaning |
|---|---|
| **Confirmed** | The job text itself mentions visa sponsorship / relocation support / AEWV |
| **Verified employer** | Employer name found on an official list (name match - confirm with recruiter) |
| **Check** | NZ job: real DevOps role, but you must check the employer's INZ accreditation |

Official lists used (downloaded fresh each run):
- UK - Home Office Register of Licensed Sponsors (Skilled Worker, A-rated)
- Netherlands - IND public register of recognised sponsors (Work)
- Ireland - DETE "employment permits issued to companies" spreadsheet
- Denmark - SIRI Fast-track certified companies (the accelerated-approval employer list)
- New Zealand - INZ only allows one-employer-at-a-time lookups, so add employers you have
  checked to `accredited_employers_nz.txt`

Job sources: Arbeitnow, EuropeVisaJobs, Adzuna (GB/NL/DE/NZ), and direct company career boards
(Greenhouse / Lever / Ashby public APIs, listed in `ats_boards.json`).

## One-time setup
1. **Gmail App Password**: turn on 2-Step Verification, then https://myaccount.google.com/apppasswords
2. **Adzuna free key** (adds NZ, UK, NL, DE job feeds): https://developer.adzuna.com -> register -> copy App ID and App Key.
3. Create a private GitHub repo, upload this folder (keep `.github/workflows/daily.yml`).
4. Repo > Settings > Secrets and variables > Actions > add:
   `GMAIL_USER`, `GMAIL_APP_PASSWORD`, `TO_EMAIL` (all saravagv@gmail.com / the app password),
   `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`.
5. Actions tab > "Job ads automation" > Run workflow. Check inbox + spam.

Without the Adzuna secrets the script still runs; the email footer says that source was skipped.

## LinkedIn (set up as LinkedIn alerts - not scraped)
LinkedIn's terms forbid automated scraping and it blocks cloud servers, so use its own alerts:
LinkedIn > Jobs > search > set location > toggle "Set alert" > Frequency: Daily > Notify by email.
Create one alert per country with this keyword search:

`("DevOps" OR "SRE" OR "Site Reliability" OR "Platform Engineer" OR "Cloud Engineer") AND ("visa sponsorship" OR "relocation" OR "sponsorship")`

Locations: United Kingdom, Netherlands, Germany, Ireland, Denmark, New Zealand.
Optional Gmail filter: from LinkedIn job alerts -> apply label "Job ads Automation".
Do the same on Seek NZ / Trade Me Jobs (NZ) and Jobindex (Denmark) if you want more coverage.

## Tuning
- `ats_boards.json`: add or remove company career boards. Wrong tokens are listed in the email footer.
- `job_digest.py`: `TITLE_INCLUDE` / `TITLE_EXCLUDE` (roles), env `TARGET_COUNTRIES`, `MAX_AGE_DAYS`,
  `MAX_CHECK` (NZ "Check" roles per day, default 15), `SEND_EMPTY=0`.
- Local test: `pip install -r requirements.txt && python job_digest.py --dry-run`

## Known limits
- First email = last 14 days; later emails only new roles (`seen.json` is committed back by the workflow).
- Register matching is by employer name (legal entity names differ from brand names), so treat
  "Verified employer" as "this employer can sponsor", not "this job is sponsored".
- Denmark and Ireland have no Adzuna feed; coverage comes from EuropeVisaJobs, company boards and
  LinkedIn alerts.
# Job-ads-Automation
