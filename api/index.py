"""FastAPI backend for Strategy List Creation & Directory Audit Automation."""

import asyncio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from api.directories import DEFAULT_DIRECTORIES
from api.audit_engine import extract_ground_truth, audit_listing

app = FastAPI(title="Strategy List Automation API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ExtractRequest(BaseModel):
    website_url: str


class DirectoryItem(BaseModel):
    name: str
    url: str
    signup_url: str = ""
    type: str = "Directory"


class AuditRequest(BaseModel):
    website_url: str
    business_name: str | None = None
    phone: str | None = None
    directories: list[DirectoryItem] | None = None


@app.get("/api/health")
def health():
    return {"status": "ok", "directories_loaded": len(DEFAULT_DIRECTORIES)}


@app.get("/api/directories")
def get_directories():
    return {"directories": DEFAULT_DIRECTORIES}


@app.post("/api/extract")
async def extract(req: ExtractRequest):
    return await extract_ground_truth(req.website_url)


@app.post("/api/audit")
async def run_audit(req: AuditRequest):
    gt = await extract_ground_truth(req.website_url)
    if req.business_name:
        gt["business_name"] = req.business_name.strip()
    if req.phone:
        gt["phone"] = req.phone.strip()

    dirs = [d.model_dump() for d in req.directories] if req.directories else DEFAULT_DIRECTORIES
    sem = asyncio.Semaphore(12)

    async def bounded_audit(d: dict):
        async with sem:
            return await audit_listing(d, gt)

    rows = await asyncio.gather(*(bounded_audit(d) for d in dirs))

    summary = {
        "total": len(rows),
        "already_exist": sum(1 for r in rows if r["outreach_status"] == "Already Exist"),
        "exist_with_error": sum(1 for r in rows if r["outreach_status"] == "Exist with Error"),
        "opportunity": sum(1 for r in rows if r["outreach_status"] in ("AM Approved", "Paid listing")),
    }
    return {"ground_truth": gt, "summary": summary, "rows": rows}
