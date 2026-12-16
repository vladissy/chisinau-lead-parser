from __future__ import annotations

import uuid

import httpx
from playwright.async_api import Browser

from app.models import Lead, ParseRequest, SourceName
from app.scrapers.base import BaseScraper, LogFn
from app.services.registry_enricher import (
    apply_data2b_detail_to_lead,
    fetch_data2b_company_detail,
    search_data2b_companies,
)
from app.services.url_classifier import is_in_chisinau

# Common Russian -> Romanian niche stems to broaden Moldovan registry search
RU_TO_RO_HINTS: dict[str, str] = {
    "стоматология": "dent",
    "стоматолог": "dent",
    "автосервис": "auto",
    "авто": "auto",
    "салон красоты": "beauty",
    "красота": "beauty",
    "парикмахерская": "frizerie",
    "ремонт": "construct",
    "строительство": "construct",
    "мебель": "mobila",
    "окна": "ferestre",
    "цветы": "flori",
    "кафе": "cafe",
    "ресторан": "restaurant",
    "доставка": "livrare",
    "клининг": "curatenie",
    "уборка": "curatenie",
    "бухгалтерия": "contabil",
    "юрист": "jurid",
    "фитнес": "fitness",
    "фото": "foto",
    "туризм": "turism",
    "одежда": "haine",
    "ветеринар": "vet",
}


def _build_queries(keyword: str) -> list[str]:
    kw = keyword.strip()
    queries = [kw]
    low = kw.lower()
    for ru_key, ro_val in RU_TO_RO_HINTS.items():
        if ru_key in low and ro_val not in low:
            queries.append(ro_val)
            break
    return queries


class Data2BScraper(BaseScraper):
    name = SourceName.DATA2B.value

    async def scrape(
        self,
        request: ParseRequest,
        browser: Browser | None,
        log: LogFn,
    ) -> list[Lead]:
        leads: list[Lead] = []
        queries = _build_queries(request.keyword)
        await log(f"[Data2B.md] Поиск компаний в реестре Молдовы: {', '.join(queries)}")

        candidates: list[dict] = []
        seen_idnos: set[str] = set()

        async with httpx.AsyncClient(
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
        ) as client:
            for q in queries:
                items = await search_data2b_companies(
                    client, q, limit=request.max_per_source * 3
                )
                for item in items:
                    idno = str(item.get("idno") or "")
                    if not idno or idno in seen_idnos:
                        continue
                    addr = item.get("address") or ""
                    if addr and not is_in_chisinau(addr):
                        continue
                    seen_idnos.add(idno)
                    candidates.append(item)

        if not candidates:
            await log("[Data2B.md] Компании по запросу в Кишинёве не найдены.")
            return leads

        # Prioritize companies without web contacts when require_no_website is enabled
        if request.require_no_website:
            candidates.sort(key=lambda x: (bool(x.get("has_web_contacts")), not bool(x.get("has_phone_contacts"))))

        selected = candidates[: request.max_per_source]
        await log(
            f"[Data2B.md] Найдено {len(candidates)} компаний в Кишинёве, загружаю финансы и контакты для {len(selected)}..."
        )

        for idx, item in enumerate(selected, start=1):
            idno = str(item.get("idno") or "")
            slug = str(item.get("slug") or "")
            name = item.get("name") or f"IDNO {idno}"
            url = f"https://data2b.md/ro/companies/{idno}/{slug}"

            lead = Lead(
                id=uuid.uuid4().hex[:10],
                name=name,
                legal_name=name,
                source=self.name,
                niche=request.keyword,
                city=request.city,
                address=item.get("address") or "",
                idno=idno,
                is_company=True,
                has_website=bool(item.get("has_web_contacts")),
                source_url=url,
                registry_url=url,
            )

            if browser is not None:
                detail = await fetch_data2b_company_detail(browser, idno, slug)
                if detail:
                    apply_data2b_detail_to_lead(
                        lead,
                        detail,
                        ignore_social_as_website=request.ignore_social_as_website,
                    )

            leads.append(lead)
            if idx % 5 == 0 or idx == len(selected):
                await log(f"[Data2B.md] Обработано {idx}/{len(selected)} компаний")

        return leads
