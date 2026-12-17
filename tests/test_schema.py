import pandas as pd
import pytest

from local_datasource.providers.schema import (
    CANONICAL_SCHEMAS,
    SchemaDriftError,
    adjust_ohlc_by_adj_close,
    ensure_volume_column,
    guard_preflight_minute_span,
    map_direct,
    map_transform,
    scale_turnover_pct_to_ratio,
    scale_volume_lots_to_shares,
    to_baostock_symbol,
    to_stooq_symbol,
    to_yahoo_symbol,
)


def test_map_direct_renames_orders_and_filters():
    raw = pd.DataFrame({
        "日期": ["2026-01-03", "2026-01-01", "2026-01-02"],
        "开盘": [12.0, 10.0, 11.0],
        "最高": [13.0, 11.0, 12.0],
        "最低": [11.5, 9.5, 10.5],
        "收盘": [12.5, 10.5, 11.5],
        "成交量": [300, 100, 200],
        "成交额": [3600, 1000, 2200],
    })
    rename = {"日期": "date", "开盘": "open", "最高": "high", "最低": "low", "收盘": "close", "成交量": "volume", "成交额": "amount"}
    out = map_direct(raw, "stock_daily", rename=rename, start_date="2026-01-01", end_date="2026-01-02")
    assert list(out.columns[:6]) == ["date", "open", "high", "low", "close", "volume"]
    assert "amount" in out.columns
    assert list(out["date"]) == ["2026-01-01", "2026-01-02"]


def test_map_direct_raises_schema_drift_on_missing_required_col():
    raw = pd.DataFrame({"date": ["2026-01-01"], "close": [10.0]})
    with pytest.raises(SchemaDriftError, match="stock_daily"):
        map_direct(raw, "stock_daily")


def test_map_transform_scales_lots_to_shares():
    raw = pd.DataFrame({
        "日期": ["2026-01-02"],
        "开盘": [10.0],
        "最高": [11.0],
        "最低": [9.5],
        "收盘": [10.5],
        "成交量": [15],
    })
    rename = {"日期": "date", "开盘": "open", "最高": "high", "最低": "low", "收盘": "close", "成交量": "volume"}
    out = map_transform(
        raw,
        "stock_daily",
        rename=rename,
        transforms=[scale_volume_lots_to_shares],
    )
    assert out["volume"].iloc[0] == 1500


def test_scale_turnover_pct_to_ratio():
    df = pd.DataFrame({
        "date": ["2026-01-02", "2026-01-03"],
        "turnover": [0.36, "1.25"],
    })
    out = scale_turnover_pct_to_ratio(df)
    assert out["turnover"].iloc[0] == pytest.approx(0.0036)
    assert out["turnover"].iloc[1] == pytest.approx(0.0125)

    no_turnover = pd.DataFrame({"date": ["2026-01-02"], "close": [10.0]})
    out2 = scale_turnover_pct_to_ratio(no_turnover)
    assert list(out2.columns) == ["date", "close"]


def test_adjust_ohlc_by_adj_close_scales_prices():
    df = pd.DataFrame({
        "date": ["2026-01-01"],
        "open": [100.0],
        "high": [110.0],
        "low": [90.0],
        "close": [100.0],
        "adj close": [50.0],
        "volume": [1000],
    })
    out = adjust_ohlc_by_adj_close(df)
    assert out["open"].iloc[0] == pytest.approx(50.0)
    assert out["high"].iloc[0] == pytest.approx(55.0)
    assert out["low"].iloc[0] == pytest.approx(45.0)
    assert out["close"].iloc[0] == pytest.approx(50.0)


def test_ensure_volume_column_adds_zero_when_missing():
    df = pd.DataFrame({"date": ["2026-01-01"], "open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5]})
    out = ensure_volume_column(df)
    assert "volume" in out.columns
    assert out["volume"].iloc[0] == 0.0


def test_preflight_minute_span_allows_within_limit_and_blocks_excess():
    guard_preflight_minute_span("1", "2026-01-01", "2026-01-10")
    guard_preflight_minute_span("5", "2026-01-01", "2026-03-01")
    guard_preflight_minute_span("60", "2026-01-01", "2026-06-01")

    with pytest.raises(ValueError, match="daily"):
        guard_preflight_minute_span("1", "2025-01-01", "2026-01-01")
    with pytest.raises(ValueError, match="align_series"):
        guard_preflight_minute_span("5", "2025-01-01", "2026-01-01")
    with pytest.raises(ValueError, match="Wind"):
        guard_preflight_minute_span("60", "2020-01-01", "2026-01-01")


def test_symbol_converters():
    assert to_yahoo_symbol("sh600519", "a") == "600519.SS"
    assert to_yahoo_symbol("sz000001", "a") == "000001.SZ"
    assert to_yahoo_symbol("00700", "hk") == "0700.HK"
    assert to_yahoo_symbol("aapl", "us") == "AAPL"
    assert to_stooq_symbol("sh600519", "a") == "600519.cn"
    assert to_stooq_symbol("00700", "hk") == "700.hk"
    assert to_stooq_symbol("AAPL", "us") == "aapl.us"
    assert to_baostock_symbol("sh600519") == "sh.600519"
    assert to_baostock_symbol("sz000001") == "sz.000001"


def test_canonical_schema_required_cols_contracts():
    assert CANONICAL_SCHEMAS["futures_daily"].required_cols == (
        "date", "open", "high", "low", "close", "volume", "hold", "settle"
    )
    assert CANONICAL_SCHEMAS["fx_daily"].required_cols == ("date", "close")
    assert CANONICAL_SCHEMAS["global_index_daily"].required_cols == (
        "date", "open", "high", "low", "close"
    )


def test_map_empty_or_none_returns_empty_dataframe():
    assert map_direct(pd.DataFrame(), "stock_daily").empty
    assert map_direct(None, "stock_daily").empty  # type: ignore[arg-type]
    assert map_transform(pd.DataFrame(), "stock_daily", transforms=[scale_volume_lots_to_shares]).empty
    assert map_transform(None, "stock_daily", transforms=[scale_volume_lots_to_shares]).empty  # type: ignore[arg-type]


def test_symbol_converters_extended_markets():
    assert to_yahoo_symbol("sh000300", "index") == "000300.SS"
    assert to_yahoo_symbol("sz399001", "index") == "399001.SZ"
    assert to_yahoo_symbol("sh510300", "etf") == "510300.SS"

    assert to_stooq_symbol("sh510300", "etf") == "510300.cn"
    assert to_stooq_symbol("sh000001", "index") == "^shc"
    assert to_stooq_symbol("000001", "index") == "^shc"
    assert to_stooq_symbol("sh000300", "index") == "000300.cn"
    assert to_stooq_symbol("sz399001", "index") == "399001.cn"
    assert to_stooq_symbol("USDCNH=X", "fx") == "usdcnh"
    assert to_stooq_symbol("eurusd", "fx") == "eurusd"
