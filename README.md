# Strategy List Automation — Directory & Citation Auditor

Automated web app that takes any business or hotel website URL, extracts its Ground Truth (Name, Phone, Domain), audits 29+ directories & travel/event sites, detects listing errors, and exports a Google Sheets-ready Strategy List.

## Features
- **Ground Truth Extractor**: Auto-detects official business name, phone, and domain from any website URL.
- **Directory Audit Engine**: Searches each directory (`Serper.dev` API if `SERPER_API_KEY` is set, or automatic DuckDuckGo fallback), verifies NAP & website URL on found listings, and flags `Already Exist`, `Exist with Error`, or `Opportunity`.
- **Google Sheets Ready**: One-click **Copy for Google Sheets (TSV)** or **Export CSV** matching `Site Name`, `Site URL`, `Preview URL`, `Outreach Status`, `Outreach Notes`, and `AM Review Status`.
- **Vercel & Local Ready**: FastAPI backend + static frontend.

## Run Locally
```bash
pip install -r requirements.txt
uvicorn api.index:app --reload
```
Open `http://127.0.0.1:8000` (or serve `public/index.html` with Vercel CLI `vercel dev`).

## Optional Environment Variables
- `SERPER_API_KEY`: Google Search API key from serper.dev for faster, higher-accuracy directory discovery.
