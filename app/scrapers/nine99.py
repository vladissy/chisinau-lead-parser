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
    extract_urls_from_text,
    normalize_phone,
)

PHONE_REGEX = re.compile(r"(?:\+?373[\s\-()]*)?(?:0?\s?[267]\d[\s\-()]*\d{3}[\s\-()]*\d{3})")


async def _block_media(route: Route) -> None:
    if route.request.resource_type in {"image", "media", "font"}:
        await route.abort()
    else:
        await route.continue_()


class Nine99Scraper(BaseScraper):
    name = SourceName.NINE99.value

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
            "https://999.md/ru/search?query="
            + urllib.parse.quote(request.keyword.strip())
        )
        await log(f"[999.md] Ищу объявления по запросу «{request.keyword}»...")

        ctx = await new_stealth_context(browser, locale="ru-RU")
        page = await ctx.new_page()
        await page.route("**/*", _block_media)

        try:
            await page.goto(search_url, wait_until="domcontentloaded", timeout=25000)
            try:
                await page.wait_for_selector('a[href^="/ru/"]', timeout=10000)
            except Exception:
                pass
            await page.wait_for_timeout(2500)

            # Collect organic /ru/<digits> listing links (skip sponsored SEARCH_HEADER boosters)
            raw_links = await page.eval_on_selector_all(
                'a[href*="/ru/"]',
                """els => els.map(e => ({
                    href: e.getAttribute('href') || '',
                    text: (e.innerText || '').trim()
                }))""",
            )

            ad_urls: list[str] = []
            seen_ids: set[str] = set()
            for item in raw_links:
                href = item.get("href") or ""
                if "SEARCH_HEADER" in href:
                    continue
                m = re.match(r"^/ru/(\d{6,})(?:\?|$)", href)
                if not m:
                    continue
                ad_id = m.group(1)
                if ad_id in seen_ids:
                    continue
                seen_ids.add(ad_id)
                ad_urls.append(f"https://999.md/ru/{ad_id}")
                if len(ad_urls) >= request.max_per_source:
                    break

            await log(f"[999.md] Найдено {len(ad_urls)} объявлений, извлекаю контакты и описания...")

            for idx, ad_url in enumerate(ad_urls, start=1):
                try:
                    await page.goto(ad_url, wait_until="domcontentloaded", timeout=18000)
                    await page.wait_for_timeout(1200)

                    data = await page.evaluate(
                        """() => {
                            const h1 = document.querySelector('h1');
                            const title = h1 ? h1.innerText.trim() : '';

                            const telLinks = Array.from(document.querySelectorAll('a[href^="tel:"]'))
                                .map(a => a.getAttribute('href').replace('tel:', '').trim());

                            const extLinks = Array.from(document.querySelectorAll('a[href^="http"]'))
                                .map(a => a.href)
                                .filter(h => !h.includes('999.md') && !h.includes('simpals') && !h.includes('google') && !h.includes('apple.com'));

                            const bodyText = (document.body.innerText || '').slice(0, 6000);

                            // Try to extract author/seller name
                            const authorEl = document.querySelector('a[href*="/profile/"], [class*="owner"], [class*="seller"]');
                            const author = authorEl ? authorEl.innerText.trim().split('\\n')[0] : '';

                            // Try to extract region/city
                            const regionMatch = bodyText.match(/(?:Регион|Город|Кишин[её]в|Chi[șs]in[ăa]u)[^\\n]{0,60}/i);
                            const region = regionMatch ? regionMatch[0].trim() : '';

                            return { title, telLinks, extLinks, bodyText, author, region };
                        }"""
                    )

                    title = (data.get("title") or "").strip()
                    if not title:
                        continue

                    body_text = data.get("bodyText") or ""
                    phone = ""
                    if data.get("telLinks"):
                        phone = normalize_phone(data["telLinks"][0])
                    else:
                        pm = PHONE_REGEX.search(body_text)
                        if pm:
                            phone = normalize_phone(pm.group(0))

                    # Find URLs in description and external links
                    candidate_urls = list(data.get("extLinks") or []) + extract_urls_from_text(body_text)
                    primary_site, socials = classify_urls(
                        candidate_urls,
                        ignore_social_as_website=request.ignore_social_as_website,
                    )

                    author = (data.get("author") or "").strip()
                    display_name = f"{title} ({author})" if author and author.lower() not in title.lower() else title

                    leads.append(
                        Lead(
                            id=uuid.uuid4().hex[:10],
                            name=display_name[:120],
                            source=self.name,
                            niche=request.keyword,
                            city=request.city,
                            phone=phone,
                            address=data.get("region") or "Кишинёв (999.md)",
                            category=request.keyword,
                            website=primary_site,
                            has_website=bool(primary_site),
                            social_links=socials,
                            source_url=ad_url,
                        )
                    )
                except Exception:
                    continue

                if idx % 5 == 0 or idx == len(ad_urls):
                    await log(f"[999.md] Обработано {idx}/{len(ad_urls)} объявлений")

        except Exception as exc:
            await log(f"[999.md] Ошибка парсинга: {exc}")
        finally:
            await ctx.close()

        return leads
