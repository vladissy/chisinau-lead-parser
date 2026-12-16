from __future__ import annotations

import re
import urllib.parse
import uuid

from playwright.async_api import Browser, Route

from app.models import Lead, ParseRequest, SourceName
from app.scrapers.base import BaseScraper, LogFn
from app.services.browser import new_stealth_context
from app.services.url_classifier import (
    classify_urls,
    is_in_chisinau,
    normalize_phone,
)


async def _block_heavy(route: Route) -> None:
    if route.request.resource_type in {"image", "media", "font", "stylesheet"}:
        await route.abort()
    else:
        await route.continue_()


class YellowPagesScraper(BaseScraper):
    name = SourceName.YELLOWPAGES.value

    async def scrape(
        self,
        request: ParseRequest,
        browser: Browser | None,
        log: LogFn,
    ) -> list[Lead]:
        if browser is None:
            return []

        leads: list[Lead] = []
        search_url = (
            "https://www.yellowpages.md/ru/companies?search="
            + urllib.parse.quote(request.keyword.strip())
        )
        await log(f"[YellowPages.md] Поиск компаний по запросу «{request.keyword}»...")

        ctx = await new_stealth_context(browser, locale="ru-RU")
        page = await ctx.new_page()
        await page.route("**/*", _block_heavy)

        try:
            await page.goto(search_url, wait_until="domcontentloaded", timeout=22000)
            await page.wait_for_timeout(2500)

            raw_links = await page.eval_on_selector_all(
                'a[href*="/companies/"]',
                "els => els.map(e => ({ href: e.getAttribute('href') || '', text: (e.innerText || '').trim() }))",
            )

            company_urls: list[str] = []
            seen: set[str] = set()
            for item in raw_links:
                href = item.get("href") or ""
                if not re.match(r"^/(?:ru|ro)/companies/[a-z0-9\-]+-\d+", href, re.I):
                    continue
                full = f"https://www.yellowpages.md{href}"
                if full not in seen:
                    seen.add(full)
                    company_urls.append(full)
                if len(company_urls) >= request.max_per_source:
                    break

            await log(
                f"[YellowPages.md] Найдено {len(company_urls)} карточек компаний, собираю контакты..."
            )

            for idx, comp_url in enumerate(company_urls, start=1):
                try:
                    await page.goto(comp_url, wait_until="domcontentloaded", timeout=15000)
                    await page.wait_for_timeout(1200)

                    data = await page.evaluate(
                        """() => {
                            const h1 = document.querySelector('h1');
                            const name = h1 ? h1.innerText.trim() : '';

                            const telLinks = Array.from(document.querySelectorAll('a[href^="tel:"]'))
                                .map(a => a.getAttribute('href').replace('tel:', '').trim());

                            const extLinks = Array.from(document.querySelectorAll('main a[href^="http"], article a[href^="http"], .company a[href^="http"]'))
                                .map(a => a.href)
                                .filter(h => !h.includes('yellowpages.md') && !h.includes('ybp.md') && !h.includes('businesspages'));

                            const text = (document.body.innerText || '').slice(0, 4000);
                            const idnoMatch = text.match(/IDNO[:\\s]*([0-9]{13})/i);
                            const idno = idnoMatch ? idnoMatch[1] : '';

                            const addrMatch = text.match(/(?:MD-\\d{4}[^\\n]{0,90}|(?:Chi[șs]in[ăa]u|Кишин[её]в)[^\\n]{0,80})/i);
                            const address = addrMatch ? addrMatch[0].trim() : '';

                            return { name, telLinks, extLinks, idno, address };
                        }"""
                    )

                    name = (data.get("name") or "").strip()
                    if not name:
                        continue

                    address = data.get("address") or ""
                    if address and not is_in_chisinau(address):
                        continue

                    primary_site, socials = classify_urls(
                        data.get("extLinks") or [],
                        ignore_social_as_website=request.ignore_social_as_website,
                    )

                    leads.append(
                        Lead(
                            id=uuid.uuid4().hex[:10],
                            name=name,
                            source=self.name,
                            niche=request.keyword,
                            city=request.city,
                            phone=normalize_phone(
                                data["telLinks"][0] if data.get("telLinks") else ""
                            ),
                            address=address or "Кишинёв",
                            category=request.keyword,
                            website=primary_site,
                            has_website=bool(primary_site),
                            social_links=socials,
                            source_url=comp_url,
                            is_company=True,
                            idno=data.get("idno") or "",
                        )
                    )
                except Exception:
                    continue

                if idx % 5 == 0 or idx == len(company_urls):
                    await log(f"[YellowPages.md] Обработано {idx}/{len(company_urls)} компаний")

        except Exception as exc:
            await log(f"[YellowPages.md] Ошибка парсинга: {exc}")
        finally:
            await ctx.close()

        return leads
