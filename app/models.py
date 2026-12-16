from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field


class SourceName(str, Enum):
    GOOGLE_MAPS = "google_maps"
    NINE99 = "999.md"
    DATA2B = "data2b.md"
    YELLOWPAGES = "yellowpages.md"


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class ExportMode(str, Enum):
    WEBHOOK = "webhook"
    SERVICE_ACCOUNT = "service_account"
    GSHEETS_CLI = "gsheets_cli"


class ParseRequest(BaseModel):
    keyword: str = Field(..., min_length=2, max_length=120, description="Ключевое слово ниши")
    city: str = Field(default="Кишинёв", description="Город поиска")
    sources: list[SourceName] = Field(
        default_factory=lambda: [
            SourceName.GOOGLE_MAPS,
            SourceName.NINE99,
            SourceName.DATA2B,
            SourceName.YELLOWPAGES,
        ]
    )
    max_per_source: int = Field(default=15, ge=3, le=60)
    require_no_website: bool = Field(default=True)
    ignore_social_as_website: bool = Field(default=True)
    max_employees: int = Field(default=9, ge=1, le=500)
    max_turnover_mdl: float = Field(default=18_000_000.0, ge=0)
    enrich_via_registry: bool = Field(default=True)

    # Optional automatic Google Sheets export right after parsing finishes
    auto_export: bool = Field(default=False)
    export_mode: ExportMode = Field(default=ExportMode.WEBHOOK)
    webhook_url: str = Field(default="")
    spreadsheet_id: str = Field(default="")
    sheet_name: str = Field(default="Leads")


class Lead(BaseModel):
    id: str
    name: str
    source: str
    niche: str
    city: str = "Кишинёв"
    phone: str = ""
    address: str = ""
    category: str = ""
    website: str = ""
    has_website: bool = False
    social_links: list[str] = Field(default_factory=list)
    source_url: str = ""
    rating: float | None = None
    reviews_count: int | None = None

    # Moldovan registry / Data2B enrichment
    is_company: bool = False
    legal_name: str = ""
    idno: str = ""
    director: str = ""
    company_size: str = ""
    employees: int | None = None
    turnover_mdl: float | None = None
    financial_year: int | None = None
    registry_checked: bool = False
    registry_url: str = ""

    # Filtering result
    qualified: bool = True
    rejection_reasons: list[str] = Field(default_factory=list)
    parsed_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    )


class FilterStats(BaseModel):
    total_raw: int = 0
    deduplicated: int = 0
    registry_matched: int = 0
    qualified: int = 0
    rejected_has_website: int = 0
    rejected_too_many_employees: int = 0
    rejected_turnover_too_high: int = 0
    rejected_outside_chisinau: int = 0
    rejected_inactive: int = 0


class ExportRequest(BaseModel):
    job_id: str
    mode: ExportMode = ExportMode.WEBHOOK
    webhook_url: str = ""
    spreadsheet_id: str = ""
    sheet_name: str = "Leads"
    include_rejected: bool = False
    lead_ids: list[str] | None = None


class ExportResult(BaseModel):
    ok: bool
    exported_count: int = 0
    mode: str
    message: str
    spreadsheet_url: str = ""


class ParseJob(BaseModel):
    id: str
    request: ParseRequest
    status: JobStatus = JobStatus.PENDING
    progress: int = 0
    stage: str = "Ожидание запуска..."
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    finished_at: str | None = None
    leads: list[Lead] = Field(default_factory=list)
    rejected: list[Lead] = Field(default_factory=list)
    stats: FilterStats = Field(default_factory=FilterStats)
    logs: list[str] = Field(default_factory=list)
    export_result: ExportResult | None = None
    error: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
