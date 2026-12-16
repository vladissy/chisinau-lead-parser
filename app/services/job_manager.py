from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import AsyncIterator

import httpx

from app.models import (
    JobStatus,
    Lead,
    ParseJob,
    ParseRequest,
    SourceName,
)
from app.scrapers.data2b import Data2BScraper
from app.scrapers.google_maps import GoogleMapsScraper
from app.scrapers.nine99 import Nine99Scraper
from app.scrapers.yellowpages import YellowPagesScraper
from app.services.browser import launch_browser
from app.services.lead_filter import filter_and_deduplicate_leads
from app.services.registry_enricher import enrich_lead_from_registry
from app.services.sheets_exporter import export_leads


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, ParseJob] = {}
        self._subscribers: dict[str, list[asyncio.Queue[dict]]] = {}
        self._scrapers = {
            SourceName.GOOGLE_MAPS: GoogleMapsScraper(),
            SourceName.NINE99: Nine99Scraper(),
            SourceName.DATA2B: Data2BScraper(),
            SourceName.YELLOWPAGES: YellowPagesScraper(),
        }

    def list_jobs(self) -> list[ParseJob]:
        return sorted(
            self._jobs.values(), key=lambda j: j.created_at, reverse=True
        )

    def get_job(self, job_id: str) -> ParseJob | None:
        return self._jobs.get(job_id)

    def start_job(self, request: ParseRequest) -> ParseJob:
        job_id = uuid.uuid4().hex[:12]
        job = ParseJob(id=job_id, request=request, status=JobStatus.PENDING)
        self._jobs[job_id] = job
        self._subscribers[job_id] = []
        asyncio.create_task(self._run_job(job))
        return job

    async def subscribe(self, job_id: str) -> AsyncIterator[dict]:
        queue: asyncio.Queue[dict] = asyncio.Queue()
        self._subscribers.setdefault(job_id, []).append(queue)
        try:
            job = self._jobs.get(job_id)
            if job:
                yield {"type": "snapshot", "job": job.model_dump()}
                if job.status in {JobStatus.COMPLETED, JobStatus.FAILED}:
                    return
            while True:
                event = await queue.get()
                yield event
                if event.get("type") == "done":
                    break
        finally:
            subs = self._subscribers.get(job_id, [])
            if queue in subs:
                subs.remove(queue)

    async def _emit(self, job: ParseJob, event_type: str, payload: dict | None = None) -> None:
        msg = {"type": event_type, **(payload or {})}
        for q in list(self._subscribers.get(job.id, [])):
            await q.put(msg)

    async def _log(self, job: ParseJob, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {message}"
        job.logs.append(line)
        await self._emit(job, "log", {"line": line, "progress": job.progress, "stage": job.stage})

    async def _run_job(self, job: ParseJob) -> None:
        req = job.request
        job.status = JobStatus.RUNNING
        job.progress = 5
        job.stage = "Запуск браузера и парсеров..."
        await self._log(
            job,
            f"Старт поиска по нише «{req.keyword}» ({req.city}). "
            f"Источники: {', '.join(s.value for s in req.sources)}.",
        )

        raw_leads: list[Lead] = []
        try:
            async with launch_browser() as browser:
                total_sources = max(len(req.sources), 1)
                for idx, src in enumerate(req.sources, start=1):
                    scraper = self._scrapers.get(src)
                    if not scraper:
                        continue
                    job.stage = f"Парсинг {src.value} ({idx}/{total_sources})..."
                    job.progress = 10 + int((idx - 1) / total_sources * 50)
                    await self._log(job, f"Запускаю парсер {src.value}...")

                    async def _src_log(msg: str) -> None:
                        await self._log(job, msg)

                    try:
                        found = await scraper.scrape(req, browser, _src_log)
                        raw_leads.extend(found)
                        await self._log(
                            job, f"[{src.value}] Собрано {len(found)} записей."
                        )
                    except Exception as exc:
                        await self._log(job, f"[{src.value}] Ошибка: {exc}")

                # Enrich non-Data2B leads with Moldovan company registry (Data2B.md)
                if req.enrich_via_registry and raw_leads:
                    to_enrich = [
                        l
                        for l in raw_leads
                        if not l.registry_checked and not (req.require_no_website and l.has_website)
                    ]
                    if to_enrich:
                        job.stage = f"Проверка {len(to_enrich)} клиентов через реестр компаний Молдовы (Data2B)..."
                        job.progress = 68
                        await self._log(
                            job,
                            f"Проверяю {len(to_enrich)} клиентов без сайта в реестре Data2B.md (сотрудники ≤ {req.max_employees}, оборот ≤ {req.max_turnover_mdl:,.0f} лей)...",
                        )
                        matched = 0
                        async with httpx.AsyncClient(
                            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
                        ) as client:
                            for i, lead in enumerate(to_enrich, start=1):
                                ok = await enrich_lead_from_registry(
                                    lead,
                                    client,
                                    browser,
                                    ignore_social_as_website=req.ignore_social_as_website,
                                )
                                if ok:
                                    matched += 1
                                job.progress = 68 + int((i / len(to_enrich)) * 20)
                                if i % 5 == 0 or i == len(to_enrich):
                                    await self._log(
                                        job,
                                        f"[Реестр Data2B] Проверено {i}/{len(to_enrich)}, найдено совпадений компаний: {matched}",
                                    )

            # Strict filtering & deduplication
            job.stage = "Фильтрация и дедупликация лидов..."
            job.progress = 92
            qualified, rejected, stats = filter_and_deduplicate_leads(raw_leads, req)
            job.leads = qualified
            job.rejected = rejected
            job.stats = stats

            await self._log(
                job,
                f"Фильтрация завершена: всего {stats.total_raw} → уникальных {stats.deduplicated} → "
                f"подходящих лидов: {stats.qualified} "
                f"(отклонено: сайт={stats.rejected_has_website}, сотрудники>{req.max_employees}={stats.rejected_too_many_employees}, "
                f"оборот>{req.max_turnover_mdl/1e6:.0f}M={stats.rejected_turnover_too_high}).",
            )

            # Optional automatic export to Google Sheets
            if req.auto_export and qualified:
                job.stage = "Автоматическая выгрузка в Google Таблицу..."
                job.progress = 96
                await self._log(job, "Выгружаю подходящих лидов в Google Sheets...")
                res = await export_leads(
                    leads=qualified,
                    mode=req.export_mode,
                    webhook_url=req.webhook_url,
                    spreadsheet_id=req.spreadsheet_id,
                    sheet_name=req.sheet_name,
                )
                job.export_result = res
                await self._log(job, f"[Google Sheets] {res.message}")

            job.status = JobStatus.COMPLETED
            job.progress = 100
            job.stage = f"Готово! Найдено {len(qualified)} подходящих клиентов."
            job.finished_at = datetime.now(timezone.utc).isoformat()
            await self._emit(job, "done", {"job": job.model_dump()})

        except Exception as exc:
            job.status = JobStatus.FAILED
            job.error = str(exc)
            job.stage = f"Ошибка: {exc}"
            job.finished_at = datetime.now(timezone.utc).isoformat()
            await self._log(job, f"Критическая ошибка задачи: {exc}")
            await self._emit(job, "done", {"job": job.model_dump()})


job_manager = JobManager()
