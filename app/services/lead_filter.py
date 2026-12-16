from __future__ import annotations

import re

from app.models import FilterStats, Lead, ParseRequest
from app.services.url_classifier import (
    classify_urls,
    is_in_chisinau,
    looks_like_company,
    normalize_phone,
)

LARGE_COMPANY_SIZES = {"mijlocii", "mari", "medium", "large", "средние", "крупные"}


def _dedup_key(lead: Lead) -> str:
    if lead.idno:
        return f"idno:{lead.idno}"
    phone = normalize_phone(lead.phone)
    if phone and len(re.sub(r"\D+", "", phone)) >= 8:
        return f"phone:{phone}"
    clean_name = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ]+", "", (lead.name or "").lower())
    return f"name:{clean_name[:40]}"


def filter_and_deduplicate_leads(
    raw_leads: list[Lead], request: ParseRequest
) -> tuple[list[Lead], list[Lead], FilterStats]:
    stats = FilterStats(total_raw=len(raw_leads))
    seen: dict[str, Lead] = {}
    unique_leads: list[Lead] = []

    for lead in raw_leads:
        # Normalize phone & URLs
        lead.phone = normalize_phone(lead.phone)
        all_urls = ([lead.website] if lead.website else []) + list(lead.social_links)
        primary_site, socials = classify_urls(
            all_urls, ignore_social_as_website=request.ignore_social_as_website
        )
        lead.website = primary_site
        lead.has_website = bool(primary_site)
        lead.social_links = socials

        if not lead.is_company:
            lead.is_company = looks_like_company(lead.name, lead.legal_name, lead.idno)

        key = _dedup_key(lead)
        if key in seen:
            # Merge useful missing fields into the existing record
            existing = seen[key]
            if not existing.phone and lead.phone:
                existing.phone = lead.phone
            if not existing.address and lead.address:
                existing.address = lead.address
            if not existing.website and lead.website:
                existing.website = lead.website
                existing.has_website = True
            for s in lead.social_links:
                if s not in existing.social_links:
                    existing.social_links.append(s)
            if not existing.idno and lead.idno:
                existing.idno = lead.idno
                existing.legal_name = lead.legal_name
                existing.employees = lead.employees
                existing.turnover_mdl = lead.turnover_mdl
                existing.company_size = lead.company_size
                existing.registry_checked = lead.registry_checked
            if lead.source not in existing.source:
                existing.source = f"{existing.source}, {lead.source}"
            continue

        seen[key] = lead
        unique_leads.append(lead)

    stats.deduplicated = len(unique_leads)
    qualified: list[Lead] = []
    rejected: list[Lead] = []

    for lead in unique_leads:
        reasons = list(lead.rejection_reasons)

        if lead.registry_checked:
            stats.registry_matched += 1

        # 1. Website check (MAIN RULE #1: client must NOT have a website)
        if request.require_no_website and lead.has_website:
            reasons.append(f"Есть сайт ({lead.website})")
            stats.rejected_has_website += 1

        # 2. City check (Chisinau)
        if request.city.lower() in {"кишинёв", "кишинев", "chisinau", "chișinău"}:
            if lead.address and not is_in_chisinau(lead.address):
                reasons.append(f"Не Кишинёв ({lead.address[:40]})")
                stats.rejected_outside_chisinau += 1

        # 3. Company size / employees check (MAIN RULE #2: <= 9 employees)
        if lead.employees is not None and lead.employees > request.max_employees:
            reasons.append(
                f"Сотрудников: {lead.employees} > {request.max_employees}"
            )
            stats.rejected_too_many_employees += 1
        elif (
            lead.employees is None
            and lead.company_size
            and lead.company_size.strip().lower() in LARGE_COMPANY_SIZES
        ):
            reasons.append(f"Размер компании: {lead.company_size} (> micro)")
            stats.rejected_too_many_employees += 1

        # 4. Company turnover check (MAIN RULE #3: <= 18,000,000 MDL)
        if (
            lead.turnover_mdl is not None
            and lead.turnover_mdl > request.max_turnover_mdl
        ):
            turnover_m = lead.turnover_mdl / 1_000_000.0
            limit_m = request.max_turnover_mdl / 1_000_000.0
            reasons.append(f"Оборот: {turnover_m:.2f} млн лей > {limit_m:.1f} млн")
            stats.rejected_turnover_too_high += 1

        # 5. Inactive company check
        if any("неактивна" in r.lower() for r in reasons):
            stats.rejected_inactive += 1

        # Deduplicate reason strings
        lead.rejection_reasons = list(dict.fromkeys(reasons))
        if lead.rejection_reasons:
            lead.qualified = False
            rejected.append(lead)
        else:
            lead.qualified = True
            qualified.append(lead)

    stats.qualified = len(qualified)
    return qualified, rejected, stats
