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
| Phase 2 — Data Infrastructure | ✅ готово ([отчёт](docs/PHASE2_REPORT.md)) |
| Phase 3 — Agent Engine | ✅ готово ([отчёт](docs/PHASE3_REPORT.md)) |
| Phase 4 — Quant Analytics | ✅ готово ([отчёт](docs/PHASE4_REPORT.md)) |
| Phase 5 — Risk Engine | ✅ готово ([отчёт](docs/PHASE5_REPORT.md)) |
| Phase 6 — Paper Trading | ✅ готово ([отчёт](docs/PHASE6_REPORT.md)) |
| Phase 7 — Dashboard | ⏳ (сейчас есть страница состояния системы и данных) |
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

## Рыночные данные (Phase 2)

| Провайдер | Рынки | Ключ | REST | WebSocket |
|---|---|---|---|---|
| Binance | крипта | не нужен | ✅ | ✅ bookTicker |
| Kraken | крипта | не нужен | ✅ | ✅ ticker v2 |
| Twelve Data | Forex, акции, ETF, сырьё | нужен | ✅ | — (только на платных тарифах) |
| Alpaca | акции и ETF США (IEX) | нужен | ✅ | ✅ quotes |
| FRED | макроэкономика | нужен | ✅ | — |

Binance по умолчанию работает через `data-api.binance.vision` — официальный хост Binance для публичных рыночных данных. `api.binance.com` из некоторых стран отвечает HTTP 451.

Команды:
```powershell
.\.venv\Scripts\python.exe -m astra.cli health                          # проверить всех провайдеров
.\.venv\Scripts\python.exe -m astra.cli fetch binance BTC/USDT 1h --limit 500
.\.venv\Scripts\python.exe -m astra.cli fetch twelvedata EUR/USD 4h
.\.venv\Scripts\python.exe -m astra.cli quote kraken BTC/USD
.\.venv\Scripts\python.exe -m astra.cli macro FEDFUNDS --limit 24
.\.venv\Scripts\python.exe -m pytest -m live                            # тесты против реальных API
```

Символы пишутся в едином формате: `BTC/USDT`, `EUR/USD`, `XAU/USD`, `AAPL`. Адаптер сам переводит их в формат провайдера (например, `BTC/USD` → `XBTUSD` для Kraken).

Таймфреймы: `1m 5m 15m 30m 1h 4h 1d`.

Как обрабатываются данные:
- **Валидация.** Отклоняются свечи с нарушенным OHLC (high < low и т. п.), неположительными ценами, отрицательным объёмом, временем в будущем, дубликаты и ещё не закрытая текущая свеча. Каждая причина попадает в отчёт. Данные никогда не «чинятся» и не дополняются.
- **Источник.** У каждой свечи и котировки сохраняется, откуда она пришла (`binance:/api/v3/klines` и т. п.). Для котировки также указано, чьё это время: биржи (`exchange`) или момент получения (`received`), если провайдер время не передаёт.
- **Устойчивость.** Для каждого провайдера свой лимит запросов, повторы с экспоненциальной задержкой на 429/5xx, кеш, автоматическое переподключение WebSocket. Сбой одного провайдера не влияет на остальных.

## Агенты (Phase 3)

Цикл запускается кнопкой **Run agent cycle** на странице, через `POST /api/agents/cycle` или по расписанию (`ASTRA_AGENT_CYCLE_INTERVAL_MIN`). Агенты выполняются в порядке зависимостей. Сбой одного агента не останавливает цикл: зависящие от него агенты получают статус `blocked` с причиной.

| Агент | Что делает | Источник данных |
|---|---|---|
| Market Scanner | Обновляет свечи, отсеивает инструменты с недостаточными или устаревшими данными, строит watchlist | провайдеры → БД |
| Macro Analyst | Ставка ФРС, доходности, кривая, VIX, доллар → режим risk_on / neutral / risk_off | FRED (нужен ключ) |
| Technical Analyst | EMA 20/50/200, RSI, MACD, Bollinger, ADX, ATR, уровни → оценка от −1 до 1 | свечи |
| Quant Researcher | Волатильность, асимметрия, автокорреляция, variance ratio (режим), корреляции | свечи |
| Whale Tracker | Крупные сделки Binance (aggTrades), аномалии объёма | Binance + свечи |
| Crypto / Forex / Equity Analyst | Взгляд и уверенность по своему классу активов | результаты агентов выше |
| Fundamental Analyst | Фундаментальные показатели компаний | ⛔ источник не подключён |
| Sentiment Agent | Ширина рынка, RSI, импульс (+ VIX); новости и соцсети не подключены | свечи |
| Strategy Builder | Выбирает шаблон по режиму, создаёт сигнал только на свежем входе, стоп и цель от ATR | всё выше |
| Backtest Agent | Бэктест того же шаблона на истории до 5000 баров плюс walk‑forward с теми же параметрами; оба прогона сохраняются в Strategy Lab; сигнал помечается validated / rejected | свечи |
| Risk Manager | Передаёт проверенные бэктестом сигналы в Risk Engine; отменить решение движка не может | Risk Engine |
| Execution Agent | Исполняет одобренные решения у paper‑брокера по живой котировке, сопровождает стопы и цели | Paper broker |
| Commander | Сводка: режим, возможности, что заблокировано и почему | все агенты |
| Auditor | Независимая проверка цикла: отпечатки входов, корректность сигналов, воспроизводимость, режим paper | все агенты |

AI (`ASTRA_AI_PROVIDER`) используется только для формулировки сводки Commander. Ответ модели принимается только в виде JSON по схеме. Цифры, сигналы и решения считает детерминированный код. При `local` подходит любой OpenAI‑совместимый локальный сервер (Ollama, LM Studio).

## Strategy Lab (Phase 4)

Панель **Strategy Lab** на странице, `POST /api/lab/run` или CLI. Все расчёты идут только по сохранённым реальным свечам. Каждый прогон сохраняется в таблицу `backtest_runs` вместе с параметрами, издержками, хэшем входных данных, кривой капитала и сделками, поэтому его можно воспроизвести.

| Режим | Что делает |
|---|---|
| `single` | Один бэктест (Backtesting.py) с комиссией и спредом по классу актива, стоп и цель от ATR. Метрики: доходность, CAGR, Sharpe, Sortino, Calmar, макс. просадка и её длительность, PF, win rate, expectancy в R, buy & hold. Плюс Монте‑Карло по порядку сделок (seed 42) |
| `optimization` | Перебор сетки параметров (детерминированный порядок) по выбранной цели. Показывает долю положительных наборов, чтобы был виден риск подгонки |
| `walk_forward` | История режется на окна. Параметры выбираются только на обучающем окне, проверка идёт на следующем, невиданном. Последнее тестовое окно всегда заканчивается на самой свежей свече. В итог идут только out‑of‑sample результаты |

Шаблоны: `trend_ema`, `mean_reversion_rsi`, `donchian_breakout`, `bb_reversion`. Позиции считаются причинно: на баре *t* используются только данные до *t*, вход на открытии следующего бара.

```powershell
# догрузить историю (Binance: страницы по 1000 баров назад; Kraken: максимум 720 за запрос)
.\.venv\Scripts\python -m astra.cli backfill binance BTC/USDT 1h --bars 5000
.\.venv\Scripts\python -m astra.cli lab walk_forward binance BTC/USDT 1h trend_ema
```

API: `GET /api/lab/templates`, `POST /api/lab/run` (фоновая задача, `?wait=true` для синхронного запуска), `GET /api/lab/jobs/{id}`, `GET /api/lab/runs`, `GET /api/lab/runs/{id}`, `GET /api/lab/compare?ids=1,2`, `POST /api/data/candles/backfill`.

> Результаты бэктестов не являются прогнозом. На реальных данных BTC/USDT и SOL/USDT 1h (май–декабрь 2026) ни один шаблон не прошёл walk‑forward. Подробности в [отчёте Phase 4](docs/PHASE4_REPORT.md).

## Risk Engine (Phase 5)

Отдельный модуль `astra/risk/`, у которого приоритет над всеми AI‑агентами. Агенты могут только предложить сделку. Решение принимает движок: детерминированные правила без AI.

| Правило | Что проверяется |
|---|---|
| Kill switch | Если включён, все новые позиции отклоняются |
| Stop‑loss | Обязателен, стоит с убыточной стороны и не дальше `RISK_MAX_STOP_DISTANCE_PCT` от входа |
| Размер позиции | риск = капитал × `RISK_MAX_RISK_PER_TRADE_PCT` (но не больше остатка общего бюджета) / (расстояние до стопа + ожидаемые комиссии и проскальзывание туда и обратно). Дальше ограничение по номиналу позиции и по общей экспозиции, затем округление вниз до шага лота |
| Издержки | Если комиссии и проскальзывание туда и обратно больше `RISK_MAX_COST_TO_RISK_PCT` от расстояния до стопа, сделка отклоняется как убыточная по построению |
| Дневной убыток | P&L дня (от капитала на начало суток UTC) > −`RISK_MAX_DAILY_LOSS_PCT` |
| Просадка | От пика капитала > −`RISK_MAX_DRAWDOWN_PCT` |
| Общий риск | Сумма риска до стопов открытых позиций ≤ `RISK_MAX_TOTAL_RISK_PCT` |
| Корреляция | Не больше `RISK_MAX_CORRELATED_POSITIONS` позиций в ту же сторону с корреляцией доходностей ≥ порога. Противоположная позиция считается хеджем. Если корреляцию посчитать нельзя, позиция считается коррелированной |
| Позиции | Не больше `RISK_MAX_OPEN_POSITIONS`, не больше одной позиции на инструмент |

**Запрет обхода.**
- В БД стоит перехватчик вставки ордеров (`astra/risk/guard.py`). Ордер на открытие пройдёт только с одобренным решением движка, при этом решение должно быть неистёкшим (`RISK_DECISION_TTL_MIN`), неиспользованным, на тот же инструмент и в ту же сторону, а количество — не больше одобренного. Стоп в ордере не может быть шире одобренного. При включённом kill switch ордер на открытие не пройдёт.
- Закрывающие ордера (`reduce_only`) разрешены всегда: выход из риска не блокируется.
- Проверка «что если» (`POST /api/risk/check`) ничего не сохраняет, поэтому по её результату ордер создать нельзя.

**Kill switch.** Включается вручную (панель Risk Control, `POST /api/risk/kill-switch`) или автоматически, когда превышен дневной убыток или просадка. Выключить его может только пользователь: нужна причина и подтверждение словом `RESUME`. Все переключения записываются в `risk_events` и `audit_logs`.

**Лимиты нельзя изменить во время работы.** Эндпоинта для их изменения нет, а значения в `.env` ограничены жёсткими потолками в коде.

API: `GET /api/risk/status`, `POST /api/risk/kill-switch`, `POST /api/risk/check`, `GET /api/risk/decisions`, `GET /api/risk/decisions/{id}`, `GET /api/risk/events`.

## Paper Trading (Phase 6)

Сделки виртуальные, но цены реальные. Деньги не используются, ордера на биржу не отправляются.

- **Вход** возможен только по одобренному решению Risk Engine и только по свежей живой котировке, не старше 120 с. Покупка идёт по ask, продажа по bid, плюс проскальзывание по классу актива. Комиссия та же, что в бэктесте. Если цена ушла от одобренного входа больше чем на 25 % расстояния до стопа, ордер не ставится: реальный риск оказался бы больше одобренного.
- **Выход.** Стоп исполняется как рыночный ордер с проскальзыванием, а при гэпе — по цене открытия бара. Цель исполняется как лимитный ордер. Если на одном баре задеты и стоп, и цель, считается, что первым сработал стоп. Проверяются закрытые свечи после входа и живая котировка.
- **Фоновый монитор** проверяет позиции каждые `ASTRA_PAPER_MONITOR_INTERVAL_S` секунд и после каждого прохода делает снимок портфеля. Если превышен дневной убыток или просадка, kill switch включается автоматически.
- **Execution Agent** в цикле агентов исполняет одобренные сигналы (`ASTRA_PAPER_AUTO_EXECUTE`).
- **Ручная торговля** (`POST /api/paper/orders`) идёт тем же путём. Пользователь задаёт направление, стоп и цель; размер и одобрение определяет Risk Engine.
- **Закрытие позиции** и **закрытие всех позиций (flatten)** работают всегда, даже при включённом kill switch.
- **Учёт:** капитал = стартовый + реализованный P&L − комиссии + нереализованный P&L по последней цене. Каждая сделка хранит источник цены.

API: `GET /api/paper/portfolio`, `/positions`, `/orders`, `/trades`, `/equity`, `/performance`; `POST /api/paper/orders`, `/execute/{decision_id}`, `/positions/{id}/close`, `/flatten`, `/monitor/run`.

## Настройка `.env`

| Переменная | Назначение |
|---|---|
| `ASTRA_TRADING_MODE` | Только `paper` |
| `ASTRA_DATABASE_URL` | SQLite по умолчанию; для PostgreSQL см. пример в `.env.example` |
| `ASTRA_TWELVEDATA_API_KEY` | Forex, акции, ETF, сырьё (<https://twelvedata.com>) |
| `ASTRA_ALPACA_API_KEY_ID` / `ASTRA_ALPACA_API_SECRET_KEY` | Данные по акциям США (<https://alpaca.markets>), используются только для данных |
| `ASTRA_FRED_API_KEY` | Макроэкономика (<https://fred.stlouisfed.org/docs/api/api_key.html>) |
| `ASTRA_AI_*` | Необязательный AI‑провайдер для агентов |
| `ASTRA_BACKTEST_*` | Пороги проверки сигналов: число сделок, PF, просадка, глубина истории, число фолдов walk‑forward и доля прибыльных |
| `RISK_*` | Риск‑лимиты |

Для Binance и Kraken ключи не нужны: используются только публичные рыночные данные.

**Риск‑лимиты** читаются один раз при запуске, после чего неизменяемы (`frozen`). В API нет ни одного эндпоинта, который их меняет. У каждого лимита есть жёсткий потолок в коде, который нельзя превысить даже через `.env`; например, риск на сделку не больше 2 %. Обязательный стоп‑лосс отключить нельзя.

**API‑ключи** хранятся как `SecretStr`, не попадают в ответы API и маскируются в логах.

## Структура проекта

```
astra-quant/
├── astra/
│   ├── core/        config (неизменяемые настройки), logging (JSON + маскировка), safety, clock (UTC)
│   ├── db/          SQLAlchemy: base (UTC-тип), models, session, migrate
│   ├── data/        провайдеры, валидация, HTTP/WS, сервис данных, backfill
│   ├── agents/      движок, контекст цикла, 16 агентов (impl/)
│   ├── analytics/   indicators, strategies, backtest, performance, research, calendar
│   ├── ai/          адаптер AI-провайдера
│   ├── risk/        engine (правила), portfolio, kill_switch, service, guard
│   ├── paper/       broker (исполнение, выходы), service (ручные ордера, монитор, аналитика)
│   ├── services/    audit, lab (Strategy Lab и фоновые задачи)
│   ├── api/         FastAPI: app (middleware, обработка ошибок), routes/
│   ├── cli.py       init-db | serve | health | fetch | quote | backfill | lab | macro
│   └── env_check.py анализ среды
├── frontend/        дашборд (HTML/CSS/JS)
├── scripts/         setup / run / test / check_env (.ps1 + .bat)
├── tests/           pytest
├── docs/            отчёты по этапам
├── data/            база SQLite (не в git)
└── logs/            JSON-логи с ротацией (не в git)
```

## Таблицы базы данных
`instruments`, `market_candles`, `quotes`, `signals`, `agent_runs`, `strategies`, `orders`, `positions`, `trades`, `portfolio_snapshots`, `risk_events`, `audit_logs`, `provider_health`, `macro_observations`, `backtest_runs`, `risk_decisions`, `system_state` (здесь хранится состояние kill switch).

Все метки времени хранятся в UTC с часовым поясом; «наивные» `datetime` база отвергает. Цены и объёмы хранятся в `Numeric`, без потерь точности float.

## Принципы
- Никаких демонстрационных данных под видом реальных. Нет данных — система показывает «нет данных», а не генерирует их.
- Никаких случайных сигналов. Каждый сигнал хранит хэш входных данных, поэтому его можно воспроизвести.
- Каждая значимая операция записывается в `audit_logs`.
- Ошибка одного компонента не останавливает систему.
