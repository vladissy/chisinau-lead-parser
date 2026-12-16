from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Awaitable, Callable

from playwright.async_api import Browser

from app.models import Lead, ParseRequest

LogFn = Callable[[str], Awaitable[None]]


class BaseScraper(ABC):
    name: str = "base"

    @abstractmethod
    async def scrape(
        self,
        request: ParseRequest,
        browser: Browser | None,
        log: LogFn,
    ) -> list[Lead]:
        raise NotImplementedError
