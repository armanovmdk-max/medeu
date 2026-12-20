# ASTRA QUANT

Мультиагентная платформа для анализа рынков (крипта, Forex, акции, ETF, сырьё) в стиле Balanced Trading (интрадей + свинг).

**Режим работы: только PAPER TRADING.** Реальное исполнение ордеров отключено на трёх уровнях:
1. `ASTRA_TRADING_MODE` принимает только значение `paper`. С любым другим приложение не запустится.
2. `assert_paper_mode()` вызывается в каждом пути, который создаёт ордер.
3. В базе данных CHECK‑ограничения `mode = 'paper'` на таблицах `orders`, `positions` и `trades`.

## Статус разработки

| Этап | Статус |
|---|---|
| Phase 1 — Project Foundation | ✅ готово ([отчёт](docs/PHASE1_REPORT.md)) |
| Phase 2 — Data Infrastructure | ⏳ |
| Phase 3 — Agent Engine | ⏳ |
| Phase 4 — Quant Analytics | ⏳ |
| Phase 5 — Risk Engine | ⏳ |
| Phase 6 — Paper Trading | ⏳ |
| Phase 7 — Dashboard | ⏳ (сейчас есть страница состояния системы) |
| Phase 8 — Testing and Validation | ⏳ |

## Запуск на Windows

### Что нужно
- Windows 10/11, 64‑bit.
- **Python 3.11, 3.12 или 3.13, 64‑bit** с <https://www.python.org/downloads/windows/>. При установке отметьте **"Add python.exe to PATH"**. Рекомендуется 3.12.
- Git (необязательно), если проект клонируется, а не скачивается архивом.

### Установка (один раз)
Откройте PowerShell в папке `astra-quant` и выполните:

```powershell
scripts\setup.bat
```

Скрипт:
1. Находит Python 3.11–3.13 (через `py`‑launcher или `python`).
2. Создаёт виртуальное окружение `.venv`.
3. Устанавливает зависимости из `requirements.txt`.
4. Создаёт `.env` из `.env.example`, если файла ещё нет.
5. Создаёт базу данных `data\astra.db`.
6. Запускает проверку среды с тестом сети до каждого провайдера данных.

> Если PowerShell пишет *"running scripts is disabled"*, используйте файлы `.bat`. Они запускают `.ps1` с `-ExecutionPolicy Bypass` только для этого процесса и не меняют системные настройки.

### Запуск
```powershell
scripts\run.bat
```
Откройте <http://127.0.0.1:8000>. Документация API: <http://127.0.0.1:8000/docs>.

### Тесты
```powershell
scripts\test.bat
```

### Проверка среды
```powershell
scripts\check_env.bat            # локальные проверки
scripts\check_env.bat --network  # плюс доступность Binance, Kraken, Twelve Data, Alpaca и FRED
scripts\check_env.bat --json     # вывод в JSON
```

### Ручная установка (без скриптов)
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
copy .env.example .env
python -m astra.cli init-db
python -m astra.cli serve
```

## Настройка `.env`

| Переменная | Назначение |
|---|---|
| `ASTRA_TRADING_MODE` | Только `paper` |
| `ASTRA_DATABASE_URL` | SQLite по умолчанию; для PostgreSQL см. пример в `.env.example` |
| `ASTRA_TWELVEDATA_API_KEY` | Forex, акции, ETF, сырьё (<https://twelvedata.com>) |
| `ASTRA_ALPACA_API_KEY_ID` / `ASTRA_ALPACA_API_SECRET_KEY` | Данные по акциям США (<https://alpaca.markets>), используются только для данных |
| `ASTRA_FRED_API_KEY` | Макроэкономика (<https://fred.stlouisfed.org/docs/api/api_key.html>) |
| `ASTRA_AI_*` | Необязательный AI‑провайдер для агентов |
| `RISK_*` | Риск‑лимиты |

Для Binance и Kraken ключи не нужны: используются только публичные рыночные данные.

**Риск‑лимиты** читаются один раз при запуске, после чего неизменяемы (`frozen`). В API нет ни одного эндпоинта, который их меняет. У каждого лимита есть жёсткий потолок в коде, который нельзя превысить даже через `.env`; например, риск на сделку не больше 2 %. Обязательный стоп‑лосс отключить нельзя.

**API‑ключи** хранятся как `SecretStr`, не попадают в ответы API и маскируются в логах.

## Структура проекта

```
astra-quant/
├── astra/
│   ├── core/        config (неизменяемые настройки), logging (JSON + маскировка), safety, clock (UTC)
│   ├── db/          SQLAlchemy: base (UTC-тип), models (14 таблиц), session
│   ├── services/    audit (журнал действий в БД и в лог)
│   ├── api/         FastAPI: app (middleware, обработка ошибок), routes/
│   ├── cli.py       init-db | serve
│   └── env_check.py анализ среды
├── frontend/        дашборд (HTML/CSS/JS)
├── scripts/         setup / run / test / check_env (.ps1 + .bat)
├── tests/           pytest
├── docs/            отчёты по этапам
├── data/            база SQLite (не в git)
└── logs/            JSON-логи с ротацией (не в git)
```

## Таблицы базы данных
`instruments`, `market_candles`, `quotes`, `signals`, `agent_runs`, `strategies`, `orders`, `positions`, `trades`, `portfolio_snapshots`, `risk_events`, `audit_logs`, `provider_health`, `system_state` (здесь хранится состояние kill switch).

Все метки времени хранятся в UTC с часовым поясом; «наивные» `datetime` база отвергает. Цены и объёмы хранятся в `Numeric`, без потерь точности float.

## Принципы
- Никаких демонстрационных данных под видом реальных. Нет данных — система показывает «нет данных», а не генерирует их.
- Никаких случайных сигналов. Каждый сигнал хранит хэш входных данных, поэтому его можно воспроизвести.
- Каждая значимая операция записывается в `audit_logs`.
- Ошибка одного компонента не останавливает систему.
