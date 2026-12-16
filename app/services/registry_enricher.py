from __future__ import annotations

import asyncio
import re
import unicodedata
from typing import Any

import httpx
from playwright.async_api import Browser, Route

from app.models import Lead
from app.services.browser import new_stealth_context
from app.services.url_classifier import (
    classify_urls,
    is_in_chisinau,
    normalize_phone,
)

DATA2B_SEARCH_URL = "https://data2b.md/api/companies/"

STOP_WORDS = {
    "srl",
    "sa",
    "ii",
    "im",
    "fpc",
    "ooo",
    "ооо",
    "срл",
    "ип",
    "chisinau",
    "кишинев",
    "кишинёв",
    "moldova",
    "молдова",
    "md",
    "centru",
    "clinic",
    "clinica",
    "studio",
    "salon",
    "service",
    "group",
    "grup",
    "companie",
}


def _fold(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ\s]+", " ", stripped).lower().strip()


def _tokens(text: str) -> set[str]:
    return {t for t in _fold(text).split() if len(t) >= 2 and t not in STOP_WORDS}


def _name_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    inter = ta & tb
    return len(inter) / min(len(ta), len(tb))


async def search_data2b_companies(
    client: httpx.AsyncClient, query: str, limit: int = 20
) -> list[dict[str, Any]]:
    try:
        resp = await client.get(
            DATA2B_SEARCH_URL,
            params={"q": query, "page_size": min(limit, 50)},
            timeout=12.0,
        )
        if resp.status_code != 200:
            return []
        data = resp.json()
        return data.get("results", [])[:limit]
    except Exception:
        return []


async def _block_heavy_assets(route: Route) -> None:
    if route.request.resource_type in {"image", "media", "font", "stylesheet"}:
        await route.abort()
    else:
        await route.continue_()


async def fetch_data2b_company_detail(
    browser: Browser, idno: str, slug: str
) -> dict[str, Any] | None:
    """Open the Data2B company page with heavy assets blocked and capture its JSON API payload."""
    ctx = await new_stealth_context(browser, locale="ro-RO")
    page = await ctx.new_page()
    await page.route("**/*", _block_heavy_assets)

    captured: dict[str, Any] | None = None
    done_event = asyncio.Event()

    async def on_response(resp) -> None:
        nonlocal captured
        url = resp.url
        if (
            "/api/companies/" in url
            and resp.status == 200
            and "?" not in url
            and not url.rstrip("/").endswith("/api/companies")
        ):
            try:
                payload = await resp.json()
                if isinstance(payload, dict) and payload.get("idno"):
                    captured = payload
                    done_event.set()
            except Exception:
                pass

    page.on("response", on_response)
    try:
        url = f"https://data2b.md/ro/companies/{idno}/{slug}"
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        try:
            await asyncio.wait_for(done_event.wait(), timeout=7.0)
        except asyncio.TimeoutError:
            pass
    except Exception:
        pass
    finally:
        await ctx.close()

    return captured


def apply_data2b_detail_to_lead(
    lead: Lead, detail: dict[str, Any], ignore_social_as_website: bool = True
) -> None:
    lead.is_company = True
    lead.registry_checked = True
    lead.idno = str(detail.get("idno") or lead.idno or "")
    lead.legal_name = detail.get("short_name") or detail.get("name") or lead.legal_name
    if not lead.address and detail.get("address"):
        lead.address = detail["address"]

    # Director
    directors = detail.get("directors") or []
    if directors and isinstance(directors, list):
        first = directors[0]
        if isinstance(first, dict):
            lead.director = first.get("name", "")
        elif isinstance(first, str):
            lead.director = first

    # Activity / category
    main_act = detail.get("main_activity") or {}
    if not lead.category and isinstance(main_act, dict):
        lead.category = main_act.get("name_ru") or main_act.get("name_ro") or ""

    # Company size (Micro / Mici / Mijlocii / Mari)
    lead.company_size = str(detail.get("company_size") or "")

    # Financial KPIs (Data2B reports `sales` in thousands of MDL = mii MDL)
    kpis = detail.get("kpis") or []
    latest_kpi = None
    if isinstance(kpis, list) and kpis:
        valid = [k for k in kpis if isinstance(k, dict) and k.get("year")]
        if valid:
            latest_kpi = max(valid, key=lambda x: x["year"])

    if latest_kpi:
        lead.financial_year = int(latest_kpi["year"])
        if latest_kpi.get("employees") is not None:
            try:
                lead.employees = int(latest_kpi["employees"])
            except (ValueError, TypeError):
                pass
        if latest_kpi.get("sales") is not None:
            try:
                # Data2B `sales` is in mii MDL (thousands of lei)
                lead.turnover_mdl = round(float(latest_kpi["sales"]) * 1000.0, 2)
            except (ValueError, TypeError):
                pass

    # Fallback employee count from kompass block if KPIs didn't have it
    kompass = detail.get("kompass") or {}
    if lead.employees is None and isinstance(kompass, dict) and kompass.get("employees"):
        try:
            lead.employees = int(kompass["employees"])
        except (ValueError, TypeError):
            pass

    # Merge contacts (phones, websites, socials)
    contacts = detail.get("contacts") or {}
    if isinstance(contacts, dict):
        phones = contacts.get("phones") or []
        if not lead.phone and phones:
            lead.phone = normalize_phone(str(phones[0]))

        raw_urls: list[str] = []
        for w in contacts.get("web") or []:
            if isinstance(w, list) and w:
                raw_urls.append(str(w[0]))
            elif isinstance(w, str):
                raw_urls.append(w)

        if isinstance(kompass, dict):
            for ig in kompass.get("instagram") or []:
                raw_urls.append(f"https://instagram.com/{str(ig).lstrip('@')}")
            for fb in kompass.get("facebook") or []:
                fb_str = str(fb)
                raw_urls.append(
                    fb_str if fb_str.startswith("http") else f"https://facebook.com/{fb_str}"
                )

        if raw_urls:
            site, socials = classify_urls(
                raw_urls, ignore_social_as_website=ignore_social_as_website
            )
            if site and not lead.website:
                lead.website = site
                lead.has_website = True
            for s in socials:
                if s not in lead.social_links:
                    lead.social_links.append(s)

    if detail.get("is_active") is False:
        lead.rejection_reasons.append("Компания неактивна / ликвидирована")


async def enrich_lead_from_registry(
    lead: Lead,
    client: httpx.AsyncClient,
    browser: Browser,
    ignore_social_as_website: bool = True,
) -> bool:
    """Try to find the lead in Data2B Moldovan registry and enrich employees/turnover/IDNO."""
    if lead.registry_checked:
        return True

    # Build a clean search query from the lead name
    cleaned = re.sub(r"[\"'«»()\[\]|/\\]+", " ", lead.name or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if len(cleaned) < 3:
        return False

    # Use first 3 meaningful words for search
    words = [w for w in cleaned.split() if len(w) >= 2][:3]
    query = " ".join(words)
    if len(query) < 3:
        return False

    candidates = await search_data2b_companies(client, query, limit=8)
    if not candidates:
        return False

    best_match: dict[str, Any] | None = None
    best_score = 0.0
    for item in candidates:
        addr = item.get("address") or ""
        if addr and not is_in_chisinau(addr):
            continue
        score = _name_similarity(lead.name, item.get("name") or "")
        if score > best_score:
            best_score = score
            best_match = item

    if not best_match or best_score < 0.6:
        return False

    idno = str(best_match.get("idno") or "")
    slug = str(best_match.get("slug") or "")
    if not idno or not slug:
        return False

    lead.registry_url = f"https://data2b.md/ro/companies/{idno}/{slug}"
    detail = await fetch_data2b_company_detail(browser, idno, slug)
    if not detail:
        lead.idno = idno
        lead.legal_name = best_match.get("name") or ""
        lead.is_company = True
        return False

    apply_data2b_detail_to_lead(
        lead, detail, ignore_social_as_website=ignore_social_as_website
    )
    return True
