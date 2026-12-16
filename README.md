# Chisinau Lead Parser

Веб-приложение для локального поиска потенциальных клиентов в **Кишинёве (Республика Молдова)** по ключевому слову ниши с автоматической проверкой наличия сайта, верификацией размера компании через молдавский реестр и выгрузкой результатов в **Google Sheets**.

## Главные правила фильтрации

1. **У клиента НЕТ собственного сайта** — компании с сайтом автоматически отсеиваются (страницы в Instagram, Facebook, Telegram, TikTok, 999.md не считаются сайтом и сохраняются как соцсети).
2. **Микробизнес (если это компания SRL / ÎI / SA и т.д.)**:
   - **Не более 9 сотрудников** (`employees <= 9`)
   - **Годовой оборот не более 18 000 000 лей (MDL)** (`turnover_mdl <= 18_000_000`)
   - Проверка выполняется автоматически через открытые данные реестра компаний Молдовы (**Data2B.md / IDNO**).
3. **Локация: Кишинёв** (`Chișinău` и пригороды).

## Источники парсинга

- **Google Maps** — карточки локальных бизнесов в Кишинёве (название, телефон, адрес, рейтинг, проверка сайта).
- **999.md** — объявления и услуги мастеров/компаний в Кишинёве (телефон, описание, соцсети, проверка сайта).
- **Data2B.md** — прямой поиск по реестру компаний Молдовы с получением IDNO, директора, числа сотрудников и годового оборота в леях (MDL).
- **YellowPages.md** — бизнес-каталог Молдовы.

## Быстрый запуск

Требования: **Python 3.11+**, **uv**, **Chromium** (или `uv run playwright install chromium`).

```bash
# 1. Клонировать репозиторий
git clone https://github.com/vladissy/chisinau-lead-parser.git
cd chisinau-lead-parser

# 2. Установить зависимости
uv sync

# (Если в системе нет /usr/bin/chromium, установите браузер Playwright)
# uv run playwright install chromium

# 3. Запустить веб-приложение
./start.sh
# или:
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Откройте в браузере: **http://127.0.0.1:8000**

## Выгрузка в Google Таблицу (Google Sheets)

Приложение поддерживает 3 режима экспорта (настраиваются прямо в веб-интерфейсе через кнопку **«Настройка Google Sheets»**):

### Способ 1: Google Apps Script Webhook (самый простой, за 1 минуту)
1. Откройте вашу Google Таблицу → **Расширения → Apps Script**.
2. Скопируйте готовый скрипт из окна «Настройка Google Sheets» в веб-приложении и вставьте его в редактор.
3. Нажмите **Развернуть → Новое развертывание → Веб-приложение** (Доступ: **Все / Anyone**).
4. Скопируйте полученный URL (`https://script.google.com/macros/s/.../exec`) и вставьте в настройки парсера.

### Способ 2: Google Service Account (`gspread`)
1. Создайте Service Account в Google Cloud Console, включите Google Sheets API и скачайте JSON-ключ.
2. Поделитесь вашей Google Таблицей с email-адресом сервисного аккаунта (права редактора).
3. Укажите путь к файлу в `.env`:
   ```env
   GOOGLE_SERVICE_ACCOUNT_FILE=/path/to/service-account.json
   ```

### Способ 3: Локальный `gsheets` CLI
Если в системе установлен и авторизован `gsheets` CLI, выберите режим **Локальный gsheets CLI** и укажите ссылку или ID таблицы.

Дополнительно всегда доступен экспорт в **CSV (UTF-8)** в один клик.

## Структура проекта

```text
├── app/
│   ├── main.py                      # FastAPI сервер, REST API и SSE-стриминг прогресса
│   ├── config.py                    # Настройки приложения и лимиты фильтрации
│   ├── models.py                    # Pydantic-модели (Lead, ParseRequest, ParseJob, FilterStats)
│   ├── scrapers/
│   │   ├── google_maps.py           # Парсер Google Maps (Кишинёв)
│   │   ├── nine99.py                # Парсер 999.md (Кишинёв)
│   │   ├── data2b.py                # Парсер реестра компаний Data2B.md
│   │   └── yellowpages.py           # Парсер каталога YellowPages.md
│   └── services/
│       ├── browser.py               # Управление Chromium через Playwright
│       ├── url_classifier.py        # Классификация сайтов vs соцсетей и нормализация телефонов
│       ├── registry_enricher.py     # Обогащение лидов из Data2B.md (IDNO, штат, оборот MDL)
│       ├── lead_filter.py           # Дедупликация и строгий фильтр (нет сайта, ≤9, ≤18M MDL)
│       ├── sheets_exporter.py       # Экспорт в Google Sheets (Webhook / Service Account / CLI / CSV)
│       └── job_manager.py           # Оркестратор задач и live-логи
├── static/
│   ├── index.html                   # Веб-интерфейс (Tailwind CSS)
│   └── app.js                       # Клиентская логика, SSE-поток, таблица и настройки экспорта
├── start.sh
├── .env.example
└── pyproject.toml
```
