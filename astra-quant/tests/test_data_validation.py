from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from astra.data.schemas import NormalizedCandle, NormalizedQuote
from astra.data.validation import validate_candles, validate_quote

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def c(hour, o="100", h="105", l="95", cl="101", v="1", closed=True, minute=0):
    return NormalizedCandle("t", "X/Y", "1h", datetime(2026, 12, 20, hour, minute, tzinfo=timezone.utc),
                            D(o), D(h), D(l), D(cl), None if v is None else D(v), closed, "test")


def test_valid_series_sorted():
    good, rep = validate_candles([c(3), c(1), c(2)], now=NOW)
    assert [x.open_time.hour for x in good] == [1, 2, 3]
    assert rep.accepted == 3 and not rep.rejected and not rep.warnings


def test_rejections_with_reasons():
    bad = [c(1, h="99"),            # high below close/open
           c(2, l="102"),           # low above open
           c(3, o="0"),             # non-positive
           c(4, v="-1"),            # negative volume
           c(5, closed=False),      # still forming
           c(23),                   # future
           c(6), c(6)]              # duplicate
    good, rep = validate_candles(bad, now=NOW)
    assert [x.open_time.hour for x in good] == [6]
    reasons = {r["open_time"][11:13]: r["reasons"] for r in rep.rejected}
    assert "high below open/close/low" in reasons["01"]
    assert "low above open/close/high" in reasons["02"]
    assert "non-positive price" in reasons["03"]
    assert "negative volume" in reasons["04"]
    assert "candle not closed yet" in reasons["05"]
    assert "open_time in the future" in reasons["23"]
    assert "duplicate open_time" in reasons["06"]


def test_unclosed_allowed_when_requested():
    good, _ = validate_candles([c(1, closed=False)], closed_only=False, now=NOW)
    assert len(good) == 1


def test_gap_and_alignment_warnings():
    _, rep = validate_candles([c(1), c(4), c(5, minute=30)], now=NOW)
    assert any("gaps" in w for w in rep.warnings)
    assert any("not aligned" in w for w in rep.warnings)
    _, rep = validate_candles([c(5, minute=30)], check_alignment=False, now=NOW)
    assert not rep.warnings


def test_missing_volume_allowed():
    good, _ = validate_candles([c(1, v=None)], now=NOW)
    assert good[0].volume is None


def q(bid="1", ask="2", last=None, age=timedelta(0)):
    return NormalizedQuote("t", "X", None if bid is None else D(bid), None if ask is None else D(ask),
                           None if last is None else D(last), NOW - age, "exchange", "test")


def test_quote_checks():
    assert validate_quote(q(), now=NOW) == ([], [])
    assert "crossed book (bid > ask)" in validate_quote(q("3", "2"), now=NOW)[0]
    assert "no price" in validate_quote(q(None, None), now=NOW)[0]
    assert "non-positive price" in validate_quote(q("-1", "2"), now=NOW)[0]
    assert "timestamp in the future" in validate_quote(q(age=-timedelta(hours=1)), now=NOW)[0]
    errs, warns = validate_quote(q(age=timedelta(hours=2)), now=NOW)
    assert not errs and "stale" in warns[0]
