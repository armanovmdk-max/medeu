import os

import pytest

# Isolate tests from the developer's .env and database.
os.environ["ASTRA_ENV"] = "test"


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTRA_DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("ASTRA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("ASTRA_TRADING_MODE", "paper")
    monkeypatch.setenv("ASTRA_PAPER_MONITOR_INTERVAL_S", "0")  # tests drive the monitor explicitly
    from astra.core.config import get_risk_limits, get_settings

    get_settings.cache_clear()
    get_risk_limits.cache_clear()
    from astra.db.session import init_engine

    init_engine(get_settings().resolved_database_url)
    yield
    get_settings.cache_clear()
    get_risk_limits.cache_clear()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from astra.api.app import create_app

    with TestClient(create_app()) as c:
        yield c
