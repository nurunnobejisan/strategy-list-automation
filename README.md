# Strategy List Automation — Directory & Citation Auditor (v2.1)

Automated web app that takes any business or hotel website URL, crawls its Ground Truth (Name, Phone, Email, Address, and outbound directory links), audits **166 directories & travel/event sites** in real time, and exports a Google Sheets / Excel-ready Strategy List.

## Features
- **Multi-Signal Website Crawler**: Parses JSON-LD (`@graph`, `Hotel`, `LocalBusiness`, `Organization`), `sameAs`, `tel:`/`mailto:`, `<address>`, and `/contact`, `/contact-us`, `/about` pages in parallel.
- **Real-Time Streaming Audit (`POST /api/audit/stream`)**: Streams `ground_truth`, `directory_result`, and `complete` NDJSON events live to the UI.
- **High-Recall Directory Discovery**: Direct outbound link matching + query waterfall (`Serper.dev` primary, DuckDuckGo fallback) + candidate scoring + soft-404 & tracking-param cleaning.
- **24h TTL Cache & Force Refresh**: In-memory + `/tmp` JSON cache with `Force Refresh` toggle.
- **Google Sheets & Excel Ready**: Inline table editing + 1-click **Copy for Google Sheets (TSV)**, **Export CSV**, and **Export Excel (.xlsx)** matching `Site Name | Site URL | Domain Authority | Preview URL | AM Review Status | Outreach Status | Outreach Notes`.

## Run Locally
```bash
pip install -r requirements.txt
uvicorn api.index:app --reload
```
Run tests:
```bash
PYTHONPATH=. python3 -m pytest -v
```
