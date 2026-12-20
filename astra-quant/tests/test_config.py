import pytest
from pydantic import ValidationError

from astra.core.config import RiskLimits, Settings, get_settings


def test_default_mode_is_paper():
    assert get_settings().trading_mode == "paper"


@pytest.mark.parametrize("mode", ["live", "LIVE", "real", ""])
def test_live_mode_rejected(monkeypatch, mode):
    monkeypatch.setenv("ASTRA_TRADING_MODE", mode)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_are_immutable():
    s = get_settings()
    with pytest.raises(ValidationError):
        s.trading_mode = "live"  # type: ignore[misc]


def test_risk_limits_immutable_and_capped(monkeypatch):
    r = RiskLimits()
    with pytest.raises(ValidationError):
        r.max_daily_loss_pct = 50  # type: ignore[misc]
    monkeypatch.setenv("RISK_MAX_RISK_PER_TRADE_PCT", "5")
    with pytest.raises(ValidationError):
        RiskLimits()


def test_stop_loss_cannot_be_disabled(monkeypatch):
    monkeypatch.setenv("RISK_REQUIRE_STOP_LOSS", "false")
    with pytest.raises(ValidationError):
        RiskLimits()


def test_public_view_has_no_secrets(monkeypatch):
    monkeypatch.setenv("ASTRA_TWELVEDATA_API_KEY", "td-super-secret-123")
    monkeypatch.setenv("ASTRA_FRED_API_KEY", "fred-secret-456")
    s = Settings()
    view = repr(s.public_view())
    assert "td-super-secret-123" not in view and "fred-secret-456" not in view
    assert "td-super-secret-123" not in repr(s)
    assert s.public_view()["provider_credentials"]["twelvedata"] is True
    assert s.public_view()["provider_credentials"]["alpaca"] is False


def test_relative_sqlite_path_resolves_to_project(monkeypatch):
    from astra.core.config import PROJECT_ROOT

    monkeypatch.setenv("ASTRA_DATABASE_URL", "sqlite:///data/x.db")
    assert Settings().resolved_database_url == f"sqlite:///{(PROJECT_ROOT / 'data/x.db').as_posix()}"
