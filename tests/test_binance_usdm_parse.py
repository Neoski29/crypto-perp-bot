"""Binance USDM bulk CSV parsers — no network."""

from __future__ import annotations

import pytest

from crypto_perp_bot.market_data.historical import (
    _parse_binance_funding_csv,
    _parse_binance_kline_csv,
)


def test_parse_kline_csv_with_and_without_header():
    raw = (
        b"open_time,open,high,low,close,volume,close_time\n"
        b"1735689600000,100,101,99,100.5,12,1735689899999\n"
        b"1735689900000,100.5,102,100,101,8,1735690199999\n"
    )
    rows = _parse_binance_kline_csv(raw)
    assert len(rows) == 2
    assert rows[0][0] == 1735689600
    assert rows[0][1] == 100.0
    assert rows[1][4] == 101.0

    raw2 = b"1735689600000,100,101,99,100.5,12\n"
    rows2 = _parse_binance_kline_csv(raw2)
    assert len(rows2) == 1
    assert rows2[0][5] == 12.0


def test_parse_funding_csv_skips_interval_hours():
    raw = (
        b"calc_time,funding_interval_hours,last_funding_rate\n"
        b"1735689600000,8,0.0001\n"
        b"1735718400000,8,-0.00025\n"
    )
    rows = _parse_binance_funding_csv(raw)
    assert len(rows) == 2
    assert rows[0][1] == pytest.approx(0.0001)
    assert rows[1][1] == pytest.approx(-0.00025)
