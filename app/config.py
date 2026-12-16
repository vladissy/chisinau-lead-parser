from __future__ import annotations

import os
import shutil
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8000
    chromium_path: str | None = None
    headless: bool = True

    # Default qualification criteria (Moldova micro-enterprise limits)
    default_city: str = "Кишинёв"
    default_max_employees: int = 9
    default_max_turnover_mdl: float = 18_000_000.0

    # Google Sheets export defaults (optional, can also be set from the Web UI)
    google_sheets_webhook_url: str = ""
    google_spreadsheet_id: str = ""
    google_sheet_name: str = "Leads"
    google_service_account_file: str = ""

    def resolve_chromium_path(self) -> str | None:
        if self.chromium_path and Path(self.chromium_path).exists():
            return self.chromium_path
        for candidate in (
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
        ):
            if Path(candidate).exists():
                return candidate
        found = shutil.which("chromium") or shutil.which("google-chrome")
        return found


settings = Settings()
