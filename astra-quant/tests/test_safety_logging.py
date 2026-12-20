import json
import logging

import pytest

from astra.core.logging import JsonFormatter, redact
from astra.core.safety import LiveTradingForbidden, assert_paper_mode


def test_assert_paper_mode():
    assert_paper_mode("paper")
    with pytest.raises(LiveTradingForbidden):
        assert_paper_mode("live")


@pytest.mark.parametrize("raw", [
    "api_key=abc123secret", 'apikey: "abc123secret"', "Authorization: abc123secret",
    "https://x/y?symbol=AAPL&apikey=abc123secret", '{"APCA-API-SECRET-KEY": "abc123secret"}',
])
def test_redaction(raw):
    assert "abc123secret" not in redact(raw)


def test_json_formatter_redacts_context():
    rec = logging.LogRecord("astra.t", logging.INFO, __file__, 1, "token=zzzsecret", None, None)
    rec.ctx = {"url": "https://a/b?api_key=zzzsecret"}
    out = JsonFormatter().format(rec)
    assert "zzzsecret" not in out
    assert json.loads(out)["level"] == "INFO"
