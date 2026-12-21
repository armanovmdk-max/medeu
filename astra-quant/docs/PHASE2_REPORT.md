# Phase 2 — Data Infrastructure: отчёт о готовности

## 1. Созданные файлы
| Файл | Назначение |
|---|---|
| `astra/data/schemas.py` | Единые структуры: свеча, котировка, макро‑наблюдение, инструмент; таймфреймы |
| `astra/data/validation.py` | Валидация свечей и котировок с указанием причин |
| `astra/data/http.py` | REST‑клиент: token‑bucket лимит, повторы (429/5xx/сеть, `Retry-After`), TTL‑кеш, статистика, маскировка ключей в ошибках |
| `astra/data/ws.py` | WebSocket: подписка, переподключение с экспоненциальной задержкой, состояние |
| `astra/data/base.py` | Интерфейс адаптера и health‑check (`up` / `down` / `degraded` / `unconfigured`) |
| `astra/data/providers/binance.py` | Binance: klines, bookTicker, WS bookTicker |
| `astra/data/providers/kraken.py` | Kraken: OHLC, Ticker, SystemStatus, WS v2 ticker |
| `astra/data/providers/twelvedata.py` | Twelve Data: time_series, quote, api_usage; ключ передаётся в заголовке |
| `astra/data/providers/alpaca.py` | Alpaca: bars, latest quote, WS quotes (только рыночные данные, без торгового API) |
| `astra/data/providers/fred.py` | FRED: series observations |
| `astra/data/registry.py` | Сборка адаптеров из настроек и лимиты запросов для каждого провайдера |
| `astra/data/service.py` | Загрузка → валидация → сохранение без дубликатов; health; чтение из БД; аудит |
| `astra/data/streams.py` | Менеджер живых потоков (запись в БД не чаще раза в 5 с на символ) |
| `astra/api/routes/data.py` | `/api/data/*` |
| `astra/cli.py` | Команды `health`, `fetch`, `quote`, `macro` |
| `astra/db/models.py` | Новая таблица `macro_observations` |
| `frontend/index.html` | Раздел «Data providers» и «Market data» |
| `tests/test_data_*.py`, `tests/test_live_providers.py` | Тесты |

## 2. Тесты
- **Офлайн: 75 из 75 проходят** (41 новый). Покрыто:
  - валидация: каждая причина отклонения отдельно;
  - HTTP: повторы, отказ после лимита повторов, ошибки 4xx не повторяются, маскировка ключей, кеш, ограничение частоты;
  - разбор ответа каждого провайдера;
  - сохранение без дубликатов, изоляция сбоев, health;
  - API: коды ошибок 404 / 409 / 400 / 502, после сбоя провайдера система продолжает работать;
  - WebSocket: локальный сервер, включая обрыв и переподключение.
- **Живые (`pytest -m live`): 4 прошли, 3 пропущены.** Свечи и health Binance и Kraken проходят; Twelve Data, Alpaca и FRED пропущены — ключей нет.

Тестовые фикстуры воспроизводят формат ответов провайдеров и используются только в тестах.

## 3. Реальные подключения (проверено из облачной среды)
| Провайдер | Результат |
|---|---|
| Binance REST (`data-api.binance.vision`) | ✅ 200 свечей BTC/USDT 1h сохранены, котировки получены |
| Binance REST (`api.binance.com`) | ⚠️ HTTP 451: Binance не обслуживает регион облачного сервера. Поэтому основной хост — официальное зеркало публичных данных |
| Binance WebSocket | ✅ BTC/USDT и ETH/USDT: ~580 сообщений за 6 с, 0 отклонено |
| Kraken REST | ✅ BTC/USD, ETH/USD, SOL/USD на 1h / 4h / 1d |
| Kraken WebSocket v2 | ✅ |
| Twelve Data | ❌ Хост доступен, но API отвечает 401: ключ не применился |
| Alpaca | ❌ Хост доступен, ключа нет |
| FRED | ❌ Хост доступен, ключа нет |

## 4. Найдено и исправлено
- `env_check` показывал «OK» при ответе 451 от `api.binance.com`. Теперь это предупреждение «провайдер отказывает этому региону», а основная проверка идёт через `data-api.binance.vision`.
- Health‑check Kraken делал два запроса вместо одного.
- Ошибки GET‑запросов на странице показывали только код без пояснения.
- В тестовых фикстурах было время, зависящее от текущих часов; теперь используется фиксированная дата в прошлом.

## 5. Ограничения
- WebSocket Twelve Data не реализован: на бесплатном тарифе он недоступен, а проверить его нечем.
- Котировки Binance и Kraken по REST не содержат времени биржи. Сохраняется время получения с пометкой `received`.
- Кода для Twelve Data, Alpaca и FRED проверен только на офлайн‑тестах с форматом ответов из документации. С реальными ключами он ещё не запускался.
