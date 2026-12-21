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

## Configuration

All four variables are optional. The app starts and audits correctly with none of them set — the differences are search recall and timing.

```bash
cp .env.example .env   # gitignored; or export the variables directly
```

| Variable | Used by | Default | Effect when unset |
| --- | --- | --- | --- |
| `SERPER_API_KEY` | `api/audit_engine.py` (address lookup + primary search) | empty | Queries fall back to DuckDuckGo HTML — slower, lower recall on obscure directories |
| `CACHE_TTL_SECONDS` | `api/cache.py` | `86400` (24h) | — |
| `GLOBAL_AUDIT_BUDGET_SECONDS` | `api/index.py` | `45` | — |
| `BROWSER_RENDER_ENDPOINT` | `api/verifier.py` (tier-2 WAF/empty-page fallback) | empty | Falls back to `https://r.jina.ai/<preview_url>` |

The **Force Refresh** toggle in the UI bypasses the cache regardless of `CACHE_TTL_SECONDS`. On Vercel, keep `GLOBAL_AUDIT_BUDGET_SECONDS` under the function timeout.


## Live App

<https://strategy-list-automation.vercel.app>

## Architecture

Python (FastAPI) service with focused modules:

- `api/directories.py` — master directory list (166 directories & travel/event sites).
- `api/audit_engine.py` — ground-truth crawl + citation audit engine.
- `api/priority_engine.py` — outreach priority scoring.
- `api/diff_engine.py` — diff between current and target directory lists.
- `api/verifier.py` — tier checks (soft-404, tracking params, WAF/empty-page fallbacks).
- `api/cache.py` — 24h TTL cache + force refresh.
- `api/webhook_exporter.py` — outbound export hooks.

## API

- `GET /api/health`
- `GET /api/directories`
- `POST /api/extract`
- `POST /api/audit`
- `POST /api/audit/stream` (NDJSON stream)
- `POST /api/audit/diff`
- `POST /api/export/webhook`
- `POST /api/export/google-sheets`

## Testing

```bash
PYTHONPATH=. python3 -m pytest -v
```

## Limitations

- Search recall depends on external services (Serper.dev with DuckDuckGo fallback); without `SERPER_API_KEY` recall is lower on obscure directories.
- Tier-2 fallbacks (WAF/empty-page) use `BROWSER_RENDER_ENDPOINT` (default `r.jina.ai`) when configured.

## Ecosystem

Part of the Bangla AI & search stack (SEO-Studio sync automation).

## License

MIT. See [LICENSE](LICENSE).
