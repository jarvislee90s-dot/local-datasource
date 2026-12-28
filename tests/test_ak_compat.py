"""Tests for akshare 1.20 / 1.18 dual-version compat layer."""
from __future__ import annotations

import types

import pytest

from local_datasource.providers.ak_compat import AkshareCompatError, call_ak


def test_call_ak_prefers_primary_over_legacy():
    mod = types.SimpleNamespace(
        new_fn=lambda symbol, adjust="": ("new", symbol, adjust),
        old_fn=lambda symbol, adjust="": ("old", symbol, adjust),
    )
    assert call_ak(mod, "new_fn", "old_fn", symbol="sh600519", adjust="qfq") == (
        "new", "sh600519", "qfq"
    )


def test_call_ak_falls_back_to_legacy_and_adapts_kwargs():
    mod = types.SimpleNamespace(
        old_fn=lambda symbol: ("old", symbol),
    )
    res = call_ak(
        mod,
        "new_fn",
        "old_fn",
        legacy_kwargs_fn=lambda kw: {"symbol": kw["symbol"]},
        symbol="sz128039",
        start_date="2026-01-01 00:00:00",
        end_date="2026-01-02 23:59:59",
    )
    assert res == ("old", "sz128039")


def test_call_ak_adapt_signature_for_same_name_renamed_kwargs():
    # Simulate akshare 1.18 stock_financial_report_sina(stock=..., symbol=...)
    def legacy_report(stock, symbol):
        return (stock, symbol)

    mod = types.SimpleNamespace(stock_financial_report_sina=legacy_report)
    res = call_ak(
        mod,
        "stock_financial_report_sina",
        adapt_signature=True,
        legacy_kwargs_fn=lambda kw: {"stock": kw["symbol"], "symbol": kw["indicator"]},
        symbol="sh600519",
        indicator="利润表",
    )
    assert res == ("sh600519", "利润表")


def test_call_ak_adapt_signature_keeps_primary_kwargs_when_supported():
    def modern_report(symbol, indicator):
        return ("modern", symbol, indicator)

    mod = types.SimpleNamespace(stock_financial_report_sina=modern_report)
    res = call_ak(
        mod,
        "stock_financial_report_sina",
        adapt_signature=True,
        legacy_kwargs_fn=lambda kw: {"stock": kw["symbol"], "symbol": kw["indicator"]},
        symbol="sh600519",
        indicator="资产负债表",
    )
    assert res == ("modern", "sh600519", "资产负债表")


def test_call_ak_missing_both_raises_compat_error():
    mod = types.SimpleNamespace()
    with pytest.raises(AkshareCompatError) as exc_info:
        call_ak(mod, "futures_zh_min_sina", "futures_zh_minute_sina", symbol="IF2612")
    assert isinstance(exc_info.value, AttributeError)
    assert "futures_zh_min_sina" in str(exc_info.value)
    assert "futures_zh_minute_sina" in str(exc_info.value)
