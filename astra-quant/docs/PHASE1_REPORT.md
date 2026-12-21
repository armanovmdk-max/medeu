# Phase 1 — Project Foundation: отчёт о готовности

## 1. Анализ среды
Разработка и тесты выполнялись в облачном Linux‑контейнере (Python 3.13.18, SQLite 3.53.1), а не на Windows. Поэтому код написан переносимо: `pathlib`, пути к SQLite разрешаются от корня проекта, логи в UTF‑8, скрипты `.ps1` с концами строк CRLF и обёртки `.bat`. Для анализа самой Windows‑машины сделан `astra/env_check.py` (`scripts\check_env.bat`). Он проверяет ОС, версию и разрядность Python, venv, пакеты, SQLite (JSON1, WAL), права на запись в `data/` и `logs/`, свободен ли порт, `.env`, конфиг, наличие ключей провайдеров, часы и, с флагом `--network`, доступность каждого провайдера данных.

**На Windows проект ещё не запускался.** Это первое, что нужно сделать на вашей машине: `scripts\setup.bat`.

## 2. Созданные файлы
| Файл | Назначение |
|---|---|
| `astra/core/config.py` | Неизменяемые настройки и риск‑лимиты, режим только paper, жёсткие потолки лимитов, ключи как `SecretStr` |
| `astra/core/logging.py` | JSON‑логи с ротацией и маскировкой секретов |
| `astra/core/safety.py` | `assert_paper_mode()` |
| `astra/core/clock.py` | Единый источник времени (UTC) |
| `astra/db/base.py` | Тип `UTCDateTime`: отвергает «наивные» даты, всегда возвращает UTC |
| `astra/db/models.py` | 14 таблиц, CHECK‑ограничения (только paper, high ≥ low, qty > 0, confidence в [0, 1]) |
| `astra/db/session.py` | Engine, PRAGMA для SQLite (foreign_keys, WAL, busy_timeout), `session_scope` |
| `astra/services/audit.py` | Журнал аудита (БД и лог); сбой записи аудита не роняет вызывающий код |
| `astra/api/app.py` | FastAPI: request‑id, логирование запросов, обработчик ошибок без утечки внутренних деталей |
| `astra/api/routes/system.py` | `/api/health`, `/api/system/info`, `/api/system/config` (только чтение), `/api/system/audit`, `/api/system/env-check` |
| `astra/cli.py` | `init-db`, `serve` |
| `astra/env_check.py` | Анализ среды |
| `frontend/index.html` | Страница состояния системы (все кнопки рабочие) |
| `scripts/*.ps1`, `scripts/*.bat` | setup / run / test / check_env |
| `tests/` | 34 теста |
| `README.md`, `.env.example`, `requirements.txt`, `pyproject.toml`, `.gitignore`, `.gitattributes` | |

## 3. Тесты: 34/34 прошли
- Конфигурация: режимы `live`, `LIVE`, `real` и пустая строка отвергаются; настройки неизменяемы; лимит выше потолка отвергается; стоп‑лосс отключить нельзя; секретов нет ни в `public_view`, ни в `repr`.
- БД: все таблицы созданы; ордер, позиция или сделка с `mode='live'` отвергаются самой базой; «наивная» дата отвергается; дубликат свечи и свеча с high < low отвергаются; внешние ключи соблюдаются.
- API: health, конфиг доступен только на чтение (POST, PUT, PATCH и DELETE возвращают 404 или 405), секреты не утекают ни в один эндпоинт, запуск попадает в аудит, ошибка 500 не раскрывает детали.
- Логи: маскировка `api_key=`, `apikey`, `Authorization`, заголовков Alpaca и параметров URL.

## 4. Живые проверки
- `init-db` → 14 таблиц. `serve` → `/api/health` отвечает `ok`, дашборд отдаёт HTTP 200, ошибок JS в браузере нет (проверено через Playwright).
- `ASTRA_TRADING_MODE=live` → приложение не стартует с ошибкой `must be 'paper'`.

## 5. Реальные подключения к провайдерам
`env_check --network` из этого контейнера: **все 5 провайдеров недоступны**. Ответ `403` даёт прокси облачной песочницы (хосты не в разрешённом списке), а не сами провайдеры. Это ограничение среды разработки, а не ошибка кода. Реальные подключения нужно проверить на вашей машине (`scripts\check_env.bat --network`) или открыть эти хосты в сетевых настройках облачной среды до начала Phase 2.

## 6. Известные ограничения
- Миграции схемы пока через `create_all`; Alembic будет добавлен вместе с поддержкой PostgreSQL.
- Ключей Twelve Data, Alpaca и FRED нет. Без них эти адаптеры в Phase 2 будут честно показывать статус `unconfigured`.
