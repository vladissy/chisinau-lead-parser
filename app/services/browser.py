from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from playwright.async_api import Browser, BrowserContext, async_playwright

from app.config import settings

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


@asynccontextmanager
async def launch_browser() -> AsyncIterator[Browser]:
    async with async_playwright() as p:
        launch_kwargs: dict = {
            "headless": settings.headless,
            "args": [
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--lang=ru-RU",
            ],
        }
        chromium_path = settings.resolve_chromium_path()
        if chromium_path:
            launch_kwargs["executable_path"] = chromium_path

        browser = await p.chromium.launch(**launch_kwargs)
        try:
            yield browser
        finally:
            await browser.close()


async def new_stealth_context(browser: Browser, locale: str = "ru-RU") -> BrowserContext:
    ctx = await browser.new_context(
        locale=locale,
        user_agent=USER_AGENT,
        viewport={"width": 1366, "height": 900},
        timezone_id="Europe/Chisinau",
    )
    await ctx.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
    )
    return ctx
