from __future__ import annotations

"""FastAPI backend for Strategy List Creation & Directory Audit Automation."""

import asyncio
import os
import time
import httpx
import json
from fastapi import FastAPI
from fastapi.responses import StreamingResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from api.directories import DEFAULT_DIRECTORIES
from api.diff_engine import compare_snapshots
from api.priority_engine import compute_row_priority
from api.webhook_exporter import dispatch_webhook, filter_export_rows
from api.crawler import crawl_website
from api.seo_audit import evaluate_local_seo_and_geo
from api.discovery_engine import discover_local_directories
from api.competitor_engine import build_competitor_gap_playbook
from api.outreach_generator import generate_outreach_packet
from api.roadmap_engine import build_90_day_roadmap
from api.security import sanitize_spreadsheet_cell
from api.audit_engine import (
    HEADERS,
    TIMEOUT,
    audit_listing,
    compute_nap_consistency_score,
    extract_ground_truth,
    normalize_domain,
)

app = FastAPI(title="Strategy List Automation API", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

GLOBAL_BUDGET = float(os.getenv("GLOBAL_AUDIT_BUDGET_SECONDS", "8.0" if os.getenv("VERCEL") else "45.0"))


class ExtractRequest(BaseModel):
    website_url: str


class CrawlRequest(BaseModel):
    website_url: str
    max_depth: int = 2
    max_urls: int = 25


class DirectoryItem(BaseModel):
    name: str
    url: str
    signup_url: str = ""
    type: str = "Directory"


class AuditRequest(BaseModel):
    website_url: str
    business_name: str | None = None
    phone: str | None = None
    force_refresh: bool = False
    offset: int = 0
    competitor_urls: list[str] = []
    target_vertical: str = "auto"
    directories: list[DirectoryItem] | None = None


@app.get("/api/health")
def health():
    return {"status": "ok", "directories_loaded": len(DEFAULT_DIRECTORIES)}


@app.get("/api/directories")
def get_directories():
    return {"directories": DEFAULT_DIRECTORIES}


@app.post("/api/extract")
async def extract(req: ExtractRequest):
    known = {normalize_domain(d["url"]) for d in DEFAULT_DIRECTORIES}
    return await extract_ground_truth(req.website_url, known_domains=known)


@app.post("/api/crawl")
async def crawl_site(req: CrawlRequest):
    return await crawl_website(
        req.website_url,
        max_depth=max(0, min(req.max_depth, 4)),
        max_urls=max(1, min(req.max_urls, 100)),
    )


@app.post("/api/audit")
async def run_audit(req: AuditRequest):
    start = time.monotonic()
    dirs = [d.model_dump() for d in req.directories] if req.directories else DEFAULT_DIRECTORIES
    known = {normalize_domain(d["url"]) for d in dirs}

    gt = await extract_ground_truth(req.website_url, known_domains=known)
    if req.business_name:
        gt["business_name"] = req.business_name.strip()
    if req.phone:
        gt["phone"] = req.phone.strip()

    sem = asyncio.Semaphore(10)
    limits = httpx.Limits(max_connections=20, max_keepalive_connections=10)
    rows: list[dict] = []
    cache_hits = 0

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=TIMEOUT, limits=limits) as client:
        async def bounded_audit(d: dict):
            async with sem:
                try:
                    return await audit_listing(client, d, gt, force_refresh=req.force_refresh)
                except Exception as exc:
                    return {
                        "site_name": d["name"],
                        "site_url": d["url"],
                        "domain_authority": d.get("domain_authority", ""),
                        "preview_url": "",
                        "signup_url": d.get("signup_url", ""),
                        "outreach_status": "AM Approved",
                        "outreach_notes": f"Skipped due to error ({type(exc).__name__})",
                        "am_review_status": "Not started",
                    }, False

        tasks = [asyncio.create_task(bounded_audit(d)) for d in dirs]
        remaining = max(5.0, GLOBAL_BUDGET - (time.monotonic() - start))
        done, pending = await asyncio.wait(tasks, timeout=remaining)

        for t in done:
            row, hit = t.result()
            rows.append(row)
            if hit:
                cache_hits += 1

        for t in pending:
            t.cancel()

    summary = {
        "total": len(rows),
        "already_exist": sum(1 for r in rows if r["outreach_status"] == "Already Exist"),
        "exist_with_error": sum(1 for r in rows if r["outreach_status"] == "Exist with Error"),
        "opportunity": sum(1 for r in rows if r["outreach_status"] in ("AM Approved", "Paid listing")),
        "cache_hits": cache_hits,
        "elapsed_seconds": round(time.monotonic() - start, 2),
    }
    for r in rows:
        r.update(compute_row_priority(r, gt, req.target_vertical))
    nap_score = compute_nap_consistency_score(gt, rows)
    return {"ground_truth": gt, "summary": summary, "nap_score": nap_score, "rows": rows}


@app.post("/api/audit/stream")
async def stream_audit(req: AuditRequest):
    """Stream ground_truth, directory_result, and complete NDJSON events."""
    async def event_gen():
        start = time.monotonic()
        all_dirs = [d.model_dump() for d in req.directories] if req.directories else DEFAULT_DIRECTORIES
        batch_size = int(os.getenv("AUDIT_BATCH_SIZE", "10"))
        dirs = all_dirs[req.offset : req.offset + batch_size]
        known = {normalize_domain(d["url"]) for d in all_dirs}

        gt = await extract_ground_truth(req.website_url, known_domains=known)
        if req.business_name:
            gt["business_name"] = req.business_name.strip()
        if req.phone:
            gt["phone"] = req.phone.strip()

        yield json.dumps({"type": "ground_truth", "data": gt}) + "\n"
        comp_gts = []
        for cu in (req.competitor_urls or [])[:2]:
            if cu and cu.strip():
                comp_gts.append(await extract_ground_truth(cu.strip(), known_domains=known))

        sem = asyncio.Semaphore(10)
        limits = httpx.Limits(max_connections=20, max_keepalive_connections=10)
        counts = {"total": 0, "already_exist": 0, "exist_with_error": 0, "opportunity": 0, "cache_hits": 0, "timed_out_count": 0}
        streamed_rows = []

        async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=TIMEOUT, limits=limits) as client:
            async def run_one(d: dict):
                async with sem:
                    try:
                        row, hit = await audit_listing(client, d, gt, force_refresh=req.force_refresh)
                        return d, row, hit
                    except Exception as exc:
                        return d, {
                            "site_name": d["name"], "site_url": d["url"], "domain_authority": d.get("domain_authority", ""), "preview_url": "",
                            "signup_url": d.get("signup_url", ""), "outreach_status": "AM Approved",
                            "outreach_notes": f"Skipped ({type(exc).__name__})", "am_review_status": "Not started",
                        }, False

            tasks = [asyncio.create_task(run_one(d)) for d in dirs]
            deadline = start + GLOBAL_BUDGET
            pending = set(tasks)
            while pending:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    for p in pending:
                        p.cancel()
                    counts["timed_out_count"] = len(pending)
                    break
                done, pending = await asyncio.wait(pending, timeout=min(rem, 1.5), return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    _, row, hit = t.result()
                    row.update(compute_row_priority(row, gt, req.target_vertical))
                    streamed_rows.append(row)
                    counts["total"] += 1
                    if hit:
                        counts["cache_hits"] += 1
                    st = row["outreach_status"]
                    if st == "Already Exist":
                        counts["already_exist"] += 1
                    elif st == "Exist with Error":
                        counts["exist_with_error"] += 1
                    else:
                        counts["opportunity"] += 1
                    if comp_gts and row["outreach_status"] in ("AM Approved", "Paid listing"):
                        for cgt in comp_gts:
                            crow, _ = await audit_listing(client, _, cgt, force_refresh=False)
                            if crow["outreach_status"] in ("Already Exist", "Exist with Error"):
                                row["competitor_gap"] = True
                                tag = f"[Competitor Gap: Listed on {cgt['domain']}]"
                                if tag not in row["outreach_notes"]:
                                    row["outreach_notes"] = f"{tag} {row['outreach_notes']}".strip()
                                break
                    yield json.dumps({"type": "directory_result", "row": row, "source": "cache" if hit else row.get("source", "search")}) + "\n"

        counts["elapsed_ms"] = int((time.monotonic() - start) * 1000)
        next_offset = req.offset + len(dirs)
        counts["remaining_offset"] = next_offset if next_offset < len(all_dirs) else None
        nap_score = compute_nap_consistency_score(gt, streamed_rows)
        yield json.dumps({"type": "complete", "summary": counts, "nap_score": nap_score}) + "\n"

    return StreamingResponse(event_gen(), media_type="application/x-ndjson")


class DiffRequest(BaseModel):
    baseline_snapshot: dict
    current_snapshot: dict


class SeoAuditRequest(BaseModel):
    ground_truth: dict = {}
    crawl_result: dict | None = None
    nap_score: dict | None = None
    rows: list[dict] = []


@app.post("/api/seo-audit")
def seo_audit(req: SeoAuditRequest):
    return evaluate_local_seo_and_geo(
        ground_truth=req.ground_truth,
        crawl_result=req.crawl_result,
        nap_score=req.nap_score,
        rows=req.rows,
    )


@app.post("/api/audit/diff")
def audit_diff(req: DiffRequest):
    return compare_snapshots(req.baseline_snapshot, req.current_snapshot)


class WebhookExportRequest(BaseModel):
    webhook_url: str
    secret_header: str | None = None
    export_filter: str = "all"
    ground_truth: dict = {}
    nap_score: dict | None = None
    summary: dict = {}
    rows: list[dict] = []


class GoogleSheetsExportRequest(BaseModel):
    apps_script_url: str
    sheet_name: str = "Strategy List"
    export_filter: str = "all"
    ground_truth: dict = {}
    rows: list[dict] = []


class DiscoverRequest(BaseModel):
    ground_truth: dict = {}
    max_results: int = 20


@app.post("/api/discover")
async def discover_dirs(req: DiscoverRequest):
    known = {normalize_domain(d["url"]) for d in DEFAULT_DIRECTORIES}
    items = await discover_local_directories(req.ground_truth, existing_domains=known, max_results=min(req.max_results, 30))
    return {"discovered": items, "count": len(items)}


class CompetitorGapRequest(BaseModel):
    ground_truth: dict = {}
    competitors: list[str] = []


@app.post("/api/competitors/gap")
async def competitor_gap(req: CompetitorGapRequest):
    rows = await build_competitor_gap_playbook(req.ground_truth, competitors=req.competitors)
    return {"rows": rows, "count": len(rows)}


class OutreachDraftRequest(BaseModel):
    ground_truth: dict = {}
    row: dict = {}


@app.post("/api/outreach/draft")
def draft_outreach(req: OutreachDraftRequest):
    return generate_outreach_packet(req.ground_truth, req.row)


class RoadmapRequest(BaseModel):
    ground_truth: dict = {}
    rows: list[dict] = []
    competitor_rows: list[dict] = []
    seo_audit: dict = {}


@app.post("/api/roadmap")
def roadmap(req: RoadmapRequest):
    items = build_90_day_roadmap(req.ground_truth, req.rows, req.competitor_rows, req.seo_audit)
    return {"roadmap": items, "count": len(items)}


class XlsxExportRequest(BaseModel):
    rows: list[dict] = []
    competitor_rows: list[dict] = []
    ground_truth: dict = {}
    seo_audit: dict = {}


@app.post("/api/export/xlsx")
def export_xlsx(req: XlsxExportRequest):
    import io
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    ws1 = wb.active
    ws1.title = "Strategy List"
    s1_headers = ["Site Name", "Site URL", "Domain Authority", "Preview URL", "AM Review Status", "Outreach Status", "Outreach Notes"]
    ws1.append(s1_headers)
    for cell in ws1[1]:
        cell.fill = header_fill
        cell.font = header_font
    for r in req.rows:
        ws1.append([
            r.get("site_name", ""),
            r.get("site_url", ""),
            r.get("domain_authority", ""),
            r.get("preview_url", ""),
            r.get("am_review_status", ""),
            r.get("outreach_status", ""),
            r.get("outreach_notes", ""),
        ])

    ws2 = wb.create_sheet("Competitors Already Listed Here")
    s2_headers = ["Priority", "Domain", "Authority Score", "Competitors linking (# links)", "Category", "Why it's relevant", "How to get the link", "Cost / effort"]
    ws2.append(s2_headers)
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = header_font
    for c in req.competitor_rows:
        ws2.append([c.get(h, "") for h in s2_headers])

    ws3 = wb.create_sheet("Website & SEO Audit")
    ws3.append(["Field", "Value"])
    for cell in ws3[1]:
        cell.fill = header_fill
        cell.font = header_font
    for k in ("business_name", "website_url", "phone", "address", "city", "extraction_source"):
        ws3.append([k, req.ground_truth.get(k, "")])
    if req.seo_audit:
        ws3.append(["GEO/Local SEO Readiness Score", req.seo_audit.get("readiness_score", "")])
        for rec in req.seo_audit.get("recommendations", []):
            ws3.append([f"[{rec.get('priority', '')}] {rec.get('issue', '')}", rec.get("action", "")])

    ws4 = wb.create_sheet("Outreach Scripts")
    s4_headers = ["Target Domain", "Action Type", "Contact / Submit URL", "Subject Line", "Outreach Email"]
    ws4.append(s4_headers)
    for cell in ws4[1]:
        cell.fill = header_fill
        cell.font = header_font
    for r in req.rows:
        if r.get("outreach_status") in ("Exist with Error", "Opportunity", "AM Approved"):
            pkt = generate_outreach_packet(req.ground_truth, r)
            ws4.append([
                r.get("site_name", ""),
                r.get("outreach_status", ""),
                r.get("signup_url", "") or r.get("preview_url", "") or r.get("site_url", ""),
                pkt["email_subject"],
                pkt["email_body"],
            ])

    ws5 = wb.create_sheet("90-Day Roadmap")
    s5_headers = ["Month / Sprint", "Action Item", "Target Domain / Page", "Category", "Priority", "Expected Impact", "Owner", "Status"]
    ws5.append(s5_headers)
    for cell in ws5[1]:
        cell.fill = header_fill
        cell.font = header_font
    for item in build_90_day_roadmap(req.ground_truth, req.rows, req.competitor_rows, req.seo_audit):
        ws5.append([sanitize_spreadsheet_cell(item.get(h, "")) for h in s5_headers])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="strategy_list_deliverable.xlsx"'},
    )


@app.post("/api/export/webhook")
async def export_webhook(req: WebhookExportRequest):
    filtered = filter_export_rows(req.rows, req.export_filter)
    payload = {
        "ground_truth": req.ground_truth,
        "nap_score": req.nap_score,
        "summary": req.summary,
        "rows": filtered,
    }
    return await dispatch_webhook(req.webhook_url, payload, req.secret_header)


@app.post("/api/export/google-sheets")
async def export_google_sheets(req: GoogleSheetsExportRequest):
    filtered = filter_export_rows(req.rows, req.export_filter)
    payload = {
        "sheet_name": req.sheet_name,
        "ground_truth": req.ground_truth,
        "rows": filtered,
    }
    res = await dispatch_webhook(req.apps_script_url, payload)
    return {"synced_rows": len(filtered), "status_code": res["status_code"], "response_preview": res["response_preview"]}
