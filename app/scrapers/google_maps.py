from __future__ import annotations

import re
import urllib.parse
import uuid

from playwright.async_api import Browser, Page

from app.models import Lead, ParseRequest, SourceName
from app.scrapers.base import BaseScraper, LogFn
from app.services.browser import new_stealth_context
from app.services.url_classifier import classify_urls, normalize_phone


async def _dismiss_google_consent(page: Page) -> None:
    for selector in (
        'button:has-text("Принять все")',
        'button:has-text("Accept all")',
        'button:has-text("Acceptă tot")',
        'form[action*="consent"] button',
    ):
        try:
            btn = page.locator(selector).first
            if await btn.is_visible(timeout=1500):
                await btn.click()
                await page.wait_for_timeout(1500)
                return
        except Exception:
            continue


class GoogleMapsScraper(BaseScraper):
    name = SourceName.GOOGLE_MAPS.value

    async def scrape(
        self,
        request: ParseRequest,
        browser: Browser | None,
        log: LogFn,
    ) -> list[Lead]:
        if browser is None:
            return []

        leads: list[Lead] = []
        query = f"{request.keyword} {request.city}"
        search_url = (
            "https://www.google.com/maps/search/"
            + urllib.parse.quote(query)
            + "?hl=ru"
        )
        await log(f"[Google Maps] Открываю поиск: «{query}»")

        ctx = await new_stealth_context(browser, locale="ru-RU")
        page = await ctx.new_page()

        try:
            await page.goto(search_url, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(2000)
            await _dismiss_google_consent(page)

            # Wait for either the results feed or a single place view
            try:
                await page.wait_for_selector(
                    'div[role="feed"], a[href*="/maps/place/"]', timeout=12000
                )
            except Exception:
                await log("[Google Maps] Не удалось дождаться списка карточек (возможно, пустая выдача).")
                return leads

            # Scroll feed to load enough places
            feed = page.locator('div[role="feed"]').first
            place_urls: list[str] = []
            seen_urls: set[str] = set()

            for _ in range(8):
                links = await page.eval_on_selector_all(
                    'a[href*="/maps/place/"]',
                    "els => els.map(e => e.href)",
                )
                for href in links:
                    clean = href.split("?")[0]
                    if clean not in seen_urls:
                        seen_urls.add(clean)
                        place_urls.append(href)
                if len(place_urls) >= request.max_per_source:
                    break
                try:
                    if await feed.is_visible(timeout=1000):
                        await feed.evaluate("el => el.scrollBy(0, 1400)")
                        await page.wait_for_timeout(1200)
                    else:
                        break
                except Exception:
                    break

            target_urls = place_urls[: request.max_per_source]
            await log(f"[Google Maps] Найдено {len(target_urls)} карточек, собираю контакты и наличие сайта...")

            for idx, place_url in enumerate(target_urls, start=1):
                try:
                    await page.goto(place_url, wait_until="domcontentloaded", timeout=18000)
                    await page.wait_for_timeout(1500)

                    data = await page.evaluate(
                        """() => {
                            const h1 = document.querySelector('h1');
                            const name = h1 ? h1.innerText.trim() : '';

                            const catBtn = document.querySelector('button[jsaction*="category"]');
                            const category = catBtn ? catBtn.innerText.trim() : '';

                            const addrEl = document.querySelector('button[data-item-id="address"]');
                            const address = addrEl ? (addrEl.getAttribute('aria-label') || addrEl.innerText || '').replace(/^Адрес:\\s*/i, '').trim() : '';

                            const phoneEl = document.querySelector('button[data-item-id^="phone:"]');
                            const phone = phoneEl ? (phoneEl.getAttribute('aria-label') || phoneEl.innerText || '').replace(/^Телефон:\\s*/i, '').trim() : '';

                            const siteEl = document.querySelector('a[data-item-id="authority"]');
                            const website = siteEl ? (siteEl.href || siteEl.innerText || '').trim() : '';

                            const ratingEl = document.querySelector('div.F7nice span[aria-hidden="true"]');
                            const ratingText = ratingEl ? ratingEl.innerText.trim().replace(',', '.') : '';

                            const reviewsEl = document.querySelector('div.F7nice span[aria-label*="отзыв"], div.F7nice span[aria-label*="review"]');
                            const reviewsText = reviewsEl ? (reviewsEl.getAttribute('aria-label') || reviewsEl.innerText || '') : '';

                            return { name, category, address, phone, website, ratingText, reviewsText };
                        }"""
                    )

                    name = data.get("name") or ""
                    if not name:
                        continue

                    raw_urls = [data["website"]] if data.get("website") else []
                    primary_site, socials = classify_urls(
                        raw_urls,
                        ignore_social_as_website=request.ignore_social_as_website,
                    )

                    rating = None
                    try:
                        if data.get("ratingText"):
                            rating = float(data["ratingText"])
                    except ValueError:
                        pass

                    reviews_count = None
                    if data.get("reviewsText"):
                        m = re.search(r"(\d[\d\s]*)", data["reviewsText"])
                        if m:
                            try:
                                reviews_count = int(re.sub(r"\s+", "", m.group(1)))
                            except ValueError:
                                pass

                    leads.append(
                        Lead(
                            id=uuid.uuid4().hex[:10],
                            name=name,
                            source=self.name,
                            niche=request.keyword,
                            city=request.city,
                            phone=normalize_phone(data.get("phone") or ""),
                            address=data.get("address") or "",
                            category=data.get("category") or "",
                            website=primary_site,
                            has_website=bool(primary_site),
                            social_links=socials,
                            source_url=place_url.split("?")[0],
                            rating=rating,
                            reviews_count=reviews_count,
                        )
                    )
                except Exception:
                    continue

                if idx % 5 == 0 or idx == len(target_urls):
                    await log(f"[Google Maps] Обработано {idx}/{len(target_urls)} карточек")

        except Exception as exc:
            await log(f"[Google Maps] Ошибка парсинга: {exc}")
        finally:
            await ctx.close()

        return leads
