from __future__ import annotations

import json
import shutil
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.models import ExportRequest, ExportResult, ParseJob, ParseRequest
from app.services.job_manager import job_manager
from app.services.sheets_exporter import (
    APPS_SCRIPT_TEMPLATE,
    export_leads,
    leads_to_csv,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="Chisinau Lead Parser",
    description="Локальный парсер клиентов в Кишинёве (Google Maps, 999.md, Data2B.md, YellowPages.md) с фильтром микробизнеса и выгрузкой в Google Sheets.",
    version="1.0.0",
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/config")
async def get_config() -> dict:
    return {
        "default_city": settings.default_city,
        "default_max_employees": settings.default_max_employees,
        "default_max_turnover_mdl": settings.default_max_turnover_mdl,
        "has_webhook_env": bool(settings.google_sheets_webhook_url),
        "has_service_account_env": bool(
            settings.google_service_account_file
            and Path(settings.google_service_account_file).exists()
        ),
        "has_gsheets_cli": bool(shutil.which("gsheets")),
        "default_spreadsheet_id": settings.google_spreadsheet_id,
        "default_sheet_name": settings.google_sheet_name,
        "apps_script_template": APPS_SCRIPT_TEMPLATE,
    }


@app.post("/api/jobs", response_model=ParseJob)
async def create_job(request: ParseRequest) -> ParseJob:
    if not request.sources:
        raise HTTPException(status_code=400, detail="Выберите хотя бы один источник парсинга.")
    return job_manager.start_job(request)


@app.get("/api/jobs", response_model=list[ParseJob])
async def list_jobs() -> list[ParseJob]:
    return job_manager.list_jobs()


@app.get("/api/jobs/{job_id}", response_model=ParseJob)
async def get_job(job_id: str) -> ParseJob:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")
    return job


@app.get("/api/jobs/{job_id}/stream")
async def stream_job(job_id: str) -> StreamingResponse:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")

    async def event_generator():
        async for event in job_manager.subscribe(job_id):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/export/sheets", response_model=ExportResult)
async def export_to_sheets(req: ExportRequest) -> ExportResult:
    job = job_manager.get_job(req.job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")

    leads = list(job.leads)
    if req.include_rejected:
        leads.extend(job.rejected)

    if req.lead_ids is not None:
        allowed = set(req.lead_ids)
        leads = [l for l in leads if l.id in allowed]

    result = await export_leads(
        leads=leads,
        mode=req.mode,
        webhook_url=req.webhook_url,
        spreadsheet_id=req.spreadsheet_id,
        sheet_name=req.sheet_name,
    )
    job.export_result = result
    return result


@app.get("/api/jobs/{job_id}/export.csv")
async def export_csv(job_id: str, include_rejected: bool = False) -> PlainTextResponse:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Задача не найдена.")

    leads = list(job.leads)
    if include_rejected:
        leads.extend(job.rejected)

    csv_text = leads_to_csv(leads)
    filename = f"chisinau_leads_{job.id}.csv"
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
