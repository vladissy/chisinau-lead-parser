from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import shutil
from pathlib import Path

import gspread
import httpx
from google.oauth2.service_account import Credentials

from app.config import settings
from app.models import ExportMode, ExportResult, Lead

SHEET_HEADERS = [
    "Дата парсинга",
    "Ниша",
    "Название",
    "Юр. название",
    "Источник",
    "Телефон",
    "Адрес",
    "Соцсети",
    "Сайт",
    "IDNO",
    "Директор",
    "Сотрудники",
    "Оборот (лей)",
    "Год отчёта",
    "Размер компании",
    "Рейтинг",
    "Статус",
    "Причина отклонения",
    "Ссылка на источник",
    "Ссылка Data2B",
]

APPS_SCRIPT_TEMPLATE = r"""// Вставьте этот код в Google Таблице:
// Расширения -> Apps Script -> Вставить -> Развернуть -> Новое развертывание -> Веб-приложение
// Доступ: "Все" (Anyone), затем скопируйте URL веб-приложения в наш парсер.

function doPost(e) {
  try {
    var payload = JSON.parse(e.postData.contents);
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var sheetName = payload.sheet_name || "Leads";
    var sheet = ss.getSheetByName(sheetName) || ss.insertSheet(sheetName);

    if (sheet.getLastRow() === 0 && payload.headers && payload.headers.length > 0) {
      sheet.appendRow(payload.headers);
      sheet.getRange(1, 1, 1, payload.headers.length).setFontWeight("bold");
      sheet.setFrozenRows(1);
    }

    var rows = payload.rows || [];
    if (rows.length > 0) {
      sheet
        .getRange(sheet.getLastRow() + 1, 1, rows.length, rows[0].length)
        .setValues(rows);
    }

    return ContentService.createTextOutput(
      JSON.stringify({ ok: true, added: rows.length, url: ss.getUrl() })
    ).setMimeType(ContentService.MimeType.JSON);
  } catch (err) {
    return ContentService.createTextOutput(
      JSON.stringify({ ok: false, error: String(err) })
    ).setMimeType(ContentService.MimeType.JSON);
  }
}
"""


def extract_spreadsheet_id(raw: str) -> str:
    val = (raw or "").strip()
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9\-_]+)", val)
    return m.group(1) if m else val


def lead_to_row(lead: Lead) -> list[str]:
    turnover_str = (
        f"{lead.turnover_mdl:,.0f}".replace(",", " ")
        if lead.turnover_mdl is not None
        else ""
    )
    return [
        lead.parsed_at,
        lead.niche,
        lead.name,
        lead.legal_name,
        lead.source,
        lead.phone,
        lead.address,
        ", ".join(lead.social_links),
        lead.website or "Нет",
        lead.idno,
        lead.director,
        str(lead.employees) if lead.employees is not None else "",
        turnover_str,
        str(lead.financial_year) if lead.financial_year else "",
        lead.company_size,
        f"{lead.rating}" if lead.rating is not None else "",
        "Подходит" if lead.qualified else "Отклонён",
        "; ".join(lead.rejection_reasons),
        lead.source_url,
        lead.registry_url,
    ]


def leads_to_csv(leads: list[Lead]) -> str:
    buf = io.StringIO()
    buf.write("\ufeff")  # UTF-8 BOM for Excel compatibility
    writer = csv.writer(buf)
    writer.writerow(SHEET_HEADERS)
    for lead in leads:
        writer.writerow(lead_to_row(lead))
    return buf.getvalue()


async def export_via_webhook(
    leads: list[Lead], webhook_url: str, sheet_name: str
) -> ExportResult:
    url = (webhook_url or settings.google_sheets_webhook_url).strip()
    if not url:
        return ExportResult(
            ok=False,
            mode=ExportMode.WEBHOOK.value,
            message="Укажите URL веб-приложения Google Apps Script.",
        )

    payload = {
        "sheet_name": sheet_name or "Leads",
        "headers": SHEET_HEADERS,
        "rows": [lead_to_row(lead) for lead in leads],
    }

    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=25.0) as client:
            resp = await client.post(url, json=payload)
            if resp.status_code >= 400:
                return ExportResult(
                    ok=False,
                    mode=ExportMode.WEBHOOK.value,
                    message=f"Webhook вернул ошибку HTTP {resp.status_code}: {resp.text[:200]}",
                )
            try:
                data = resp.json()
            except Exception:
                data = {"ok": True}

            if data.get("ok") is False:
                return ExportResult(
                    ok=False,
                    mode=ExportMode.WEBHOOK.value,
                    message=f"Ошибка Apps Script: {data.get('error', 'unknown')}",
                )

            return ExportResult(
                ok=True,
                exported_count=len(leads),
                mode=ExportMode.WEBHOOK.value,
                message=f"Успешно отправлено {len(leads)} лидов в Google Таблицу (лист «{sheet_name}»).",
                spreadsheet_url=data.get("url", ""),
            )
    except Exception as exc:
        return ExportResult(
            ok=False,
            mode=ExportMode.WEBHOOK.value,
            message=f"Не удалось отправить данные на Webhook: {exc}",
        )


def _export_via_service_account_sync(
    leads: list[Lead], spreadsheet_id: str, sheet_name: str
) -> ExportResult:
    sid = extract_spreadsheet_id(spreadsheet_id or settings.google_spreadsheet_id)
    sa_path = settings.google_service_account_file
    if not sid:
        return ExportResult(
            ok=False,
            mode=ExportMode.SERVICE_ACCOUNT.value,
            message="Укажите Spreadsheet ID или ссылку на Google Таблицу.",
        )
    if not sa_path or not Path(sa_path).exists():
        return ExportResult(
            ok=False,
            mode=ExportMode.SERVICE_ACCOUNT.value,
            message="Файл сервисного аккаунта GOOGLE_SERVICE_ACCOUNT_FILE не найден. Настройте .env или используйте Webhook.",
        )

    try:
        scopes = ["https://www.googleapis.com/auth/spreadsheets"]
        creds = Credentials.from_service_account_file(sa_path, scopes=scopes)
        gc = gspread.authorize(creds)
        sh = gc.open_by_key(sid)

        target_name = sheet_name or settings.google_sheet_name or "Leads"
        try:
            ws = sh.worksheet(target_name)
        except gspread.WorksheetNotFound:
            ws = sh.add_worksheet(title=target_name, rows=1000, cols=len(SHEET_HEADERS))

        existing = ws.get_all_values()
        rows_to_add = [lead_to_row(lead) for lead in leads]
        if not existing:
            ws.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")
        if rows_to_add:
            ws.append_rows(rows_to_add, value_input_option="USER_ENTERED")

        return ExportResult(
            ok=True,
            exported_count=len(leads),
            mode=ExportMode.SERVICE_ACCOUNT.value,
            message=f"Записано {len(leads)} лидов в Google Таблицу (лист «{target_name}»).",
            spreadsheet_url=f"https://docs.google.com/spreadsheets/d/{sid}/edit",
        )
    except Exception as exc:
        return ExportResult(
            ok=False,
            mode=ExportMode.SERVICE_ACCOUNT.value,
            message=f"Ошибка Google Sheets API: {exc}",
        )


async def export_via_gsheets_cli(
    leads: list[Lead], spreadsheet_id: str, sheet_name: str
) -> ExportResult:
    sid = extract_spreadsheet_id(spreadsheet_id or settings.google_spreadsheet_id)
    if not sid:
        return ExportResult(
            ok=False,
            mode=ExportMode.GSHEETS_CLI.value,
            message="Укажите Spreadsheet ID или ссылку на Google Таблицу.",
        )
    cli = shutil.which("gsheets")
    if not cli:
        return ExportResult(
            ok=False,
            mode=ExportMode.GSHEETS_CLI.value,
            message="CLI `gsheets` не найден в PATH. Используйте режим Webhook или Service Account.",
        )

    target_sheet = sheet_name or "Sheet1"
    rows = [SHEET_HEADERS] + [lead_to_row(lead) for lead in leads]
    values_json = json.dumps(rows, ensure_ascii=False)

    try:
        proc = await asyncio.create_subprocess_exec(
            cli,
            "mutate",
            "append",
            sid,
            f"{target_sheet}!A1",
            "--values",
            values_json,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            err_msg = (stderr or stdout).decode("utf-8", "ignore").strip()
            return ExportResult(
                ok=False,
                mode=ExportMode.GSHEETS_CLI.value,
                message=f"Ошибка gsheets CLI: {err_msg[:300]}",
            )
        return ExportResult(
            ok=True,
            exported_count=len(leads),
            mode=ExportMode.GSHEETS_CLI.value,
            message=f"Экспортировано {len(leads)} лидов через gsheets CLI (лист «{target_sheet}»).",
            spreadsheet_url=f"https://docs.google.com/spreadsheets/d/{sid}/edit",
        )
    except Exception as exc:
        return ExportResult(
            ok=False,
            mode=ExportMode.GSHEETS_CLI.value,
            message=f"Ошибка запуска gsheets CLI: {exc}",
        )


async def export_leads(
    leads: list[Lead],
    mode: ExportMode,
    webhook_url: str = "",
    spreadsheet_id: str = "",
    sheet_name: str = "Leads",
) -> ExportResult:
    if not leads:
        return ExportResult(
            ok=False,
            mode=mode.value,
            message="Нет лидов для экспорта.",
        )

    if mode == ExportMode.WEBHOOK:
        return await export_via_webhook(leads, webhook_url, sheet_name)
    if mode == ExportMode.SERVICE_ACCOUNT:
        return await asyncio.to_thread(
            _export_via_service_account_sync, leads, spreadsheet_id, sheet_name
        )
    if mode == ExportMode.GSHEETS_CLI:
        return await export_via_gsheets_cli(leads, spreadsheet_id, sheet_name)

    return ExportResult(ok=False, mode=mode.value, message="Неизвестный режим экспорта.")
