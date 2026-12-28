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


def test_index_min_falls_back_to_legacy_name(monkeypatch, tmp_path):
    import pandas as pd
    from local_datasource.providers import common, index
    from local_datasource.providers.router import get_router

    get_router().reset()
    day = "2026-12-07"
    slots = common.expected_cn_minute_slots(day, day, freq="5")
    monkeypatch.delattr(index.ak, "index_zh_hist_min_em", raising=False)
    monkeypatch.setattr(
        index.ak,
        "index_zh_a_hist_min_em",
        lambda symbol, period, start_date, end_date: pd.DataFrame({
            "时间": slots,
            "开盘": [3000.0] * len(slots),
            "收盘": [3010.0] * len(slots),
            "最高": [3020.0] * len(slots),
            "最低": [2990.0] * len(slots),
            "成交量": [1000.0] * len(slots),
        }),
        raising=False,
    )
    path, summary = index.query_index(
        symbol="000300", period="min", freq="5", start_date=day, end_date=day,
        source="eastmoney", file_path=str(tmp_path / "idx_legacy.csv"),
    )
    assert len(pd.read_csv(path)) == len(slots)
    assert "eastmoney" in summary


def test_convertible_bond_min_legacy_preserves_period_5(monkeypatch):
    import pandas as pd
    from local_datasource.providers import convertible_bond as cb

    seen: dict = {}

    def legacy_cov_min(symbol, period="1", start_date="", end_date=""):
        seen.update({"symbol": symbol, "period": period, "start_date": start_date, "end_date": end_date})
        return pd.DataFrame({"时间": ["2026-12-07 09:35:00"], "收盘": [120.0]})

    monkeypatch.delattr(cb.ak, "bond_cb_hist_min_em", raising=False)
    monkeypatch.setattr(cb.ak, "bond_zh_hs_cov_min", legacy_cov_min, raising=False)
    df = cb._query_history("128039", "2026-12-07", "2026-12-07", period="min")
    assert len(df) == 1
    assert seen["period"] == "5"
