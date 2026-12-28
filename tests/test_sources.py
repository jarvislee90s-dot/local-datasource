"""Offline unit tests for lightweight HTTP and lazy Baostock source adapters."""
from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from local_datasource.providers import sources


def _make_response(*, json_data=None, text: str = "", status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.json.return_value = json_data
    resp.raise_for_status.return_value = None
    return resp


def test_fetch_tencent_http_daily_qfq_and_fallback(monkeypatch):
    payload_qfq = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-01-05", "1500.0", "1510.0", "1520.0", "1490.0", "10000"],
                    ["2026-01-06", "1510.0", "1530.0", "1535.0", "1505.0", "12000", {"extra": 1}],
                ]
            }
        },
    }
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _make_response(json_data=payload_qfq)

    monkeypatch.setattr(sources.requests, "get", fake_get)

    df = sources.fetch_tencent_http_daily("sh600519", "2026-01-05", "2026-01-06", adjust="qfq")

    assert list(df.columns) == ["date", "open", "close", "high", "low", "volume"]
    assert len(df) == 2
    assert df.iloc[0]["date"] == "2026-01-05"
    assert df.iloc[0]["open"] == 1500.0
    assert df.iloc[1]["close"] == 1530.0
    assert captured["headers"] == {"User-Agent": "Mozilla/5.0"}
    assert captured["timeout"] == 15

    # Missing "qfqday" when adjust="qfq" must raise EmptySourceError (never fallback to unadjusted "day")
    from local_datasource.providers.router import EmptySourceError

    payload_day = {
        "code": 0,
        "data": {
            "sh600519": {
                "day": [
                    ["2026-01-05", "1500.0", "1510.0", "1520.0", "1490.0", "10000"],
                ]
            }
        },
    }
    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: _make_response(json_data=payload_day))
    with pytest.raises(EmptySourceError, match="qfqday"):
        sources.fetch_tencent_http_daily("sh600519", "2026-01-05", "2026-01-05", adjust="qfq")

    # adjust="none" reads "day" normally
    df_none = sources.fetch_tencent_http_daily("sh600519", "2026-01-05", "2026-01-05", adjust="none")
    assert list(df_none.columns) == ["date", "open", "close", "high", "low", "volume"]
    assert len(df_none) == 1
    assert df_none.iloc[0]["volume"] == 10000.0


def test_fetch_tencent_http_min(monkeypatch):
    payload = {
        "code": 0,
        "data": {
            "sh600519": {
                "m5": [
                    ["202601050935", "1500.0", "1505.0", "1508.0", "1499.0", "500"],
                    ["202601050940", "1505.0", "1512.0", "1515.0", "1504.0", "650"],
                ]
            }
        },
    }
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _make_response(json_data=payload)

    monkeypatch.setattr(sources.requests, "get", fake_get)

    df = sources.fetch_tencent_http_min("sh600519", freq="5")

    assert list(df.columns) == ["datetime", "open", "close", "high", "low", "volume"]
    assert len(df) == 2
    assert df.iloc[0]["datetime"] == "2026-01-05 09:35:00"
    assert df.iloc[1]["datetime"] == "2026-01-05 09:40:00"
    assert df.iloc[1]["close"] == 1512.0
    assert captured["headers"] == {"User-Agent": "Mozilla/5.0"}
    assert captured["timeout"] == 15


def test_fetch_sohu_http_daily(monkeypatch):
    payload = [
        {
            "status": 0,
            "hq": [
                ["2026-01-06", "1510.00", "1530.00", "20.00", "1.32%", "1505.00", "1535.00", "12000", "18360.00", "0.10%"],
                ["2026-01-05", "1500.00", "1510.00", "10.00", "0.67%", "1490.00", "1520.00", "10000", "15100.00", "0.08%"],
            ],
        }
    ]
    captured = {}

    def fake_get(url, params=None, headers=None, timeout=None):
        captured["headers"] = headers
        captured["timeout"] = timeout
        captured["params"] = params
        return _make_response(json_data=payload)

    monkeypatch.setattr(sources.requests, "get", fake_get)

    df = sources.fetch_sohu_http_daily("cn_600519", "2026-01-01", "2026-01-10")

    assert list(df.columns) == ["date", "open", "close", "low", "high", "volume"]
    assert len(df) == 2
    assert list(df["date"]) == ["2026-01-05", "2026-01-06"]
    assert df.iloc[0]["low"] == 1490.0
    assert df.iloc[0]["high"] == 1520.0
    assert df.iloc[1]["volume"] == 12000.0
    assert captured["headers"] == {"User-Agent": "Mozilla/5.0"}
    assert captured["timeout"] == 15


def test_fetch_stooq_daily_csv_rate_limit_and_no_data(monkeypatch):
    csv_text = (
        "Date,Open,High,Low,Close,Volume\n"
        "2026-01-05,220.0,225.0,219.0,224.0,50000000\n"
        "2026-01-06,224.0,228.0,223.0,227.5,48000000\n"
    )
    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: _make_response(text=csv_text))

    df = sources.fetch_stooq_daily("aapl.us", "2026-01-01", "2026-01-10")
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume"]
    assert len(df) == 2
    assert df.iloc[0]["close"] == 224.0

    # Rate limit text -> ConnectionError
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: _make_response(text="Exceeded the daily hits limit"),
    )
    with pytest.raises(ConnectionError, match="Exceeded|rate limit"):
        sources.fetch_stooq_daily("aapl.us", "2026-01-01", "2026-01-10")

    # No data -> empty DataFrame
    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: _make_response(text="No data"))
    df_empty = sources.fetch_stooq_daily("aapl.us", "2026-01-01", "2026-01-10")
    assert isinstance(df_empty, pd.DataFrame)
    assert df_empty.empty
    assert list(df_empty.columns) == ["date", "open", "high", "low", "close", "volume"]


def _make_fake_baostock(fields: list[str], rows: list[list[str]]):
    state = {"logged_in": False, "logged_out": False, "query_calls": []}

    class FakeResult:
        def __init__(self):
            self.error_code = "0"
            self.error_msg = "success"
            self.fields = fields
            self._idx = -1

        def next(self) -> bool:
            self._idx += 1
            return self._idx < len(rows)

        def get_row_data(self) -> list[str]:
            return rows[self._idx]

    def login():
        state["logged_in"] = True
        return SimpleNamespace(error_code="0", error_msg="success")

    def logout():
        state["logged_out"] = True
        return SimpleNamespace(error_code="0", error_msg="success")

    def query_history_k_data_plus(code, fields_arg, start_date="", end_date="", frequency="d", adjustflag="3"):
        state["query_calls"].append(
            {
                "code": code,
                "fields": fields_arg,
                "start_date": start_date,
                "end_date": end_date,
                "frequency": frequency,
                "adjustflag": adjustflag,
            }
        )
        return FakeResult()

    fake_bs = SimpleNamespace(
        login=login,
        logout=logout,
        query_history_k_data_plus=query_history_k_data_plus,
    )
    return fake_bs, state


def test_fetch_baostock_daily(monkeypatch):
    fake_bs, state = _make_fake_baostock(
        fields=["date", "open", "high", "low", "close", "volume", "amount", "turn", "pctChg"],
        rows=[
            ["2026-01-05", "1500.0", "1520.0", "1490.0", "1510.0", "10000", "15100000", "0.10", "0.67"],
        ],
    )
    monkeypatch.setitem(sys.modules, "baostock", fake_bs)

    df = sources.fetch_baostock_daily("sh.600519", start_date="2026-01-01", end_date="2026-01-10", adjust="qfq")

    assert state["logged_in"] is True
    assert state["logged_out"] is True
    assert state["query_calls"][0]["code"] == "sh.600519"
    assert state["query_calls"][0]["frequency"] == "d"
    assert state["query_calls"][0]["adjustflag"] == "2"
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "amount", "turn", "pctChg"]
    assert df.iloc[0]["close"] == 1510.0


def test_fetch_baostock_min(monkeypatch):
    fake_bs, state = _make_fake_baostock(
        fields=["time", "open", "high", "low", "close", "volume", "amount"],
        rows=[
            ["20260105093500000", "1500.0", "1508.0", "1499.0", "1505.0", "500", "752500"],
            ["20260105094000000", "1505.0", "1515.0", "1504.0", "1512.0", "650", "982800"],
        ],
    )
    monkeypatch.setitem(sys.modules, "baostock", fake_bs)

    df = sources.fetch_baostock_min(
        "sh.600519",
        freq="5",
        start_date="2026-01-05",
        end_date="2026-01-05",
        adjust="none",
    )

    assert state["logged_in"] is True
    assert state["logged_out"] is True
    assert state["query_calls"][0]["frequency"] == "5"
    assert state["query_calls"][0]["adjustflag"] == "3"
    assert "datetime" in df.columns
    assert "time" not in df.columns
    assert list(df["datetime"]) == ["2026-01-05 09:35:00", "2026-01-05 09:40:00"]
    assert df.iloc[1]["close"] == 1512.0


def test_fetch_eastmoney_us_daily_continues_to_106_when_105_raises_typeerror(monkeypatch):
    import akshare as ak
    from local_datasource.config import RoutingConfig
    from local_datasource.providers.router import SourceCandidate, SourceRouter, get_router

    get_router().reset()
    called_symbols: list[str] = []

    def fake_stock_us_hist_em(symbol, period="daily", start_date="", end_date="", adjust=""):
        called_symbols.append(symbol)
        if symbol == "105.IBM":
            raise TypeError("'NoneType' object is not subscriptable")
        if symbol == "106.IBM":
            return pd.DataFrame({"日期": ["2026-01-05"], "收盘": [220.0]})
        return pd.DataFrame()

    monkeypatch.setattr(ak, "stock_us_hist_em", fake_stock_us_hist_em)

    router = SourceRouter(RoutingConfig())
    res = router.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="eastmoney",
                region="cn",
                fetcher=lambda: sources.fetch_eastmoney_us_daily("IBM", "2026-01-01", "2026-01-10"),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: pd.DataFrame({"date": ["2026-01-05"]})),
        ],
    )
    assert called_symbols == ["105.IBM", "106.IBM"]
    assert res.source == "eastmoney"
    assert res.df.iloc[0]["收盘"] == 220.0
    assert router.is_in_cooldown("eastmoney") is False
    assert get_router().is_in_cooldown("eastmoney") is False


def test_fetch_eastmoney_us_daily_all_markets_typeerror_raises_empty_not_hard(monkeypatch):
    import akshare as ak
    from local_datasource.config import RoutingConfig
    from local_datasource.providers.router import EmptySourceError, SourceCandidate, SourceRouter

    called_symbols: list[str] = []

    def fake_stock_us_hist_em(symbol, period="daily", start_date="", end_date="", adjust=""):
        called_symbols.append(symbol)
        raise TypeError("'NoneType' object is not subscriptable")

    monkeypatch.setattr(ak, "stock_us_hist_em", fake_stock_us_hist_em)

    with pytest.raises(EmptySourceError, match="IBM"):
        sources.fetch_eastmoney_us_daily("IBM", "2026-01-01", "2026-01-10")
    assert called_symbols == ["105.IBM", "106.IBM", "107.IBM"]

    router = SourceRouter(RoutingConfig())
    res = router.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="eastmoney",
                region="cn",
                fetcher=lambda: sources.fetch_eastmoney_us_daily("IBM", "2026-01-01", "2026-01-10"),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: pd.DataFrame({"date": ["2026-01-05"]})),
        ],
    )
    assert res.source == "stooq"
    assert res.fallback_from == "eastmoney"
    assert router.is_in_cooldown("eastmoney") is False


def test_sources_requests_get_uses_configured_timeout(monkeypatch):
    from local_datasource.config import Config, RoutingConfig

    captured_timeouts: list[float] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        captured_timeouts.append(timeout)
        return _make_response(text="Date,Open,High,Low,Close,Volume\n2026-01-05,1,2,1,2,10\n")

    monkeypatch.setattr(sources.requests, "get", fake_get)
    monkeypatch.setattr(sources, "load_config", lambda: Config(routing=RoutingConfig(timeout_seconds=7.5)), raising=False)

    sources.fetch_stooq_daily("aapl.us", "2026-01-01", "2026-01-10")
    assert captured_timeouts == [7.5]

    # timeout_seconds <= 0 falls back to 15.0
    captured_timeouts.clear()
    monkeypatch.setattr(sources, "load_config", lambda: Config(routing=RoutingConfig(timeout_seconds=0)), raising=False)
    sources.fetch_stooq_daily("aapl.us", "2026-01-01", "2026-01-10")
    assert captured_timeouts == [15.0]


def test_fetch_tencent_http_daily_5y_paginates_by_2y_windows(monkeypatch):
    """5 年长区间按 2 年窗口分段拉取并合并，无 640 条截断。"""
    from local_datasource.providers import common
    from local_datasource.providers.router import EmptySourceError

    calls: list[str] = []

    def _gen_rows(start_dt: str, count: int) -> list[list[str]]:
        dates = pd.bdate_range(start_dt, periods=count)
        return [
            [d.strftime("%Y-%m-%d"), "100.0", "101.0", "102.0", "99.0", "1000"]
            for d in dates
        ]

    def _gen_verified_rows(start_dt: str, end_dt: str) -> list[list[str]]:
        return [
            [d.strftime("%Y-%m-%d"), "100.0", "101.0", "102.0", "99.0", "1000"]
            for d in pd.date_range(start_dt, end_dt, freq="D")
            if common.is_cn_trading_day(d)
        ]

    rows_2022_2023 = _gen_rows("2022-01-04", 490)
    rows_2024_2025 = _gen_rows("2024-01-02", 240) + _gen_verified_rows("2025-01-01", "2025-12-31")
    rows_2026 = _gen_verified_rows("2026-01-01", "2026-12-15")

    def fake_get(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        calls.append(param)
        parts = param.split(",")
        seg_start = parts[2]
        if seg_start == "2022-01-01":
            rows = rows_2022_2023
        elif seg_start == "2024-01-01":
            rows = rows_2024_2025
        elif seg_start == "2026-01-01":
            rows = rows_2026
        else:
            rows = []
        return _make_response(json_data={"code": 0, "data": {"sh600519": {"qfqday": rows}}})

    monkeypatch.setattr(sources.requests, "get", fake_get)

    df = sources.fetch_tencent_http_daily("sh600519", "2022-01-01", "2026-12-15", adjust="qfq")

    assert len(calls) == 3
    assert calls[0] == "sh600519,day,2022-01-01,2023-12-31,640,qfq"
    assert calls[1] == "sh600519,day,2024-01-01,2025-12-31,640,qfq"
    assert calls[2] == "sh600519,day,2026-01-01,2026-12-15,640,qfq"
    assert len(df) == len(rows_2022_2023) + len(rows_2024_2025) + len(rows_2026)
    assert df["date"].iloc[0].startswith("2022-")
    assert df["date"].is_monotonic_increasing

    # 单段返回 >= 640 条说明仍被上限截断 → 抛 EmptySourceError
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: _make_response(
            json_data={"code": 0, "data": {"sh600519": {"qfqday": _gen_rows("2022-01-04", 640)}}}
        ),
    )
    with pytest.raises(EmptySourceError, match="640"):
        sources.fetch_tencent_http_daily("sh600519", "2022-01-01", "2026-12-15", adjust="qfq")


def test_fetch_tencent_http_daily_5y_rejects_empty_trailing_segment(monkeypatch):
    """5 年请求中前两段正常、最后一段(2026)返回空 → 抛 EmptySourceError，绝不静默成功。"""
    from local_datasource.providers.router import EmptySourceError

    def _gen_rows(start_dt: str, count: int) -> list[list[str]]:
        dates = pd.bdate_range(start_dt, periods=count)
        return [
            [d.strftime("%Y-%m-%d"), "100.0", "101.0", "102.0", "99.0", "1000"]
            for d in dates
        ]

    def fake_get_empty_tail(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        seg_start = param.split(",")[2]
        if seg_start in ("2022-01-01", "2024-01-01"):
            rows = _gen_rows(seg_start, 490)
        else:
            rows = []
        return _make_response(json_data={"code": 0, "data": {"sh600519": {"qfqday": rows}}})

    monkeypatch.setattr(sources.requests, "get", fake_get_empty_tail)

    with pytest.raises(EmptySourceError, match="在有效窗口内无数据|缺失数据"):
        sources.fetch_tencent_http_daily("sh600519", "2022-01-01", "2026-12-15", adjust="qfq")


def test_fetch_tencent_http_daily_none_adjust_rejects_qfqday_only(monkeypatch):
    """adjust='none' 只认 day；响应只有 qfqday=70 无 day 时抛 EmptySourceError，绝不返回 70。"""
    from local_datasource.providers.router import EmptySourceError

    payload_only_qfq = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [["2026-01-05", "70.0", "70.0", "71.0", "69.0", "100"]],
            }
        },
    }
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: _make_response(json_data=payload_only_qfq),
    )
    with pytest.raises(EmptySourceError, match="day"):
        sources.fetch_tencent_http_daily("sh600519", "2026-01-01", "2026-01-10", adjust="none")


def test_fetch_eastmoney_us_daily_malformed_response_raises_schema_drift_and_stops(monkeypatch):
    import akshare as ak
    from local_datasource.config import RoutingConfig
    from local_datasource.providers.router import SourceCandidate, SourceRouter
    from local_datasource.providers.schema import SchemaDriftError

    called_symbols: list[str] = []

    def fake_stock_us_hist_em(symbol, period="daily", start_date="", end_date="", adjust=""):
        called_symbols.append(symbol)
        if symbol == "105.IBM":
            raise KeyError("klines")
        return pd.DataFrame({"日期": ["2026-01-05"], "收盘": [220.0]})

    monkeypatch.setattr(ak, "stock_us_hist_em", fake_stock_us_hist_em)

    # 105.IBM 抛 KeyError("klines") -> 立即抛 SchemaDriftError，不再尝试 106.IBM / 107.IBM
    with pytest.raises(SchemaDriftError, match="响应格式异常"):
        sources.fetch_eastmoney_us_daily("IBM", "2026-01-01", "2026-01-10")
    assert called_symbols == ["105.IBM"]

    # 经由路由器时，eastmoney 被判定为硬故障并进入冷却，同时切源至 stooq
    called_symbols.clear()
    router = SourceRouter(RoutingConfig())
    res = router.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="eastmoney",
                region="cn",
                fetcher=lambda: sources.fetch_eastmoney_us_daily("IBM", "2026-01-01", "2026-01-10"),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: pd.DataFrame({"date": ["2026-01-05"]})),
        ],
    )
    assert called_symbols == ["105.IBM"]
    assert res.source == "stooq"
    assert res.fallback_from == "eastmoney"
    assert router.is_in_cooldown("eastmoney") is True


def test_fetch_tencent_http_daily_hk_us_not_skip_cn_national_holiday(monkeypatch):
    """港/美股分段不误套 A 股国庆休市日历：hk00700/usAAPL 在 2026-10-01~10-07 空页必须抛 EmptySourceError。"""
    from local_datasource.providers.router import EmptySourceError

    def fake_get(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        symbol, _, seg_start, *_ = param.split(",")
        if seg_start == "2024-01-01":
            rows = [["2024-01-02", "100.0", "101.0", "102.0", "99.0", "1000"]]
        else:
            # 2026-10-01 ~ 2026-10-07 返回空
            rows = []
        return _make_response(json_data={"code": 0, "data": {symbol: {"qfqday": rows}}})

    monkeypatch.setattr(sources.requests, "get", fake_get)

    for sym in ("hk00700", "usAAPL"):
        with pytest.raises(EmptySourceError, match="无数据|缺失数据"):
            sources.fetch_tencent_http_daily(
                sym,
                start_date="2024-01-01",
                end_date="2026-10-07",
                adjust="qfq",
                listing_date="2026-10-01",
            )


def test_fetch_tencent_http_daily_effective_window_and_pre_ipo_zero_requests(monkeypatch):
    """已知上市日时：分段与单段均以 effective_start/end 发起请求并裁剪；完全上市前/纯未来空交集发 0 次请求。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.router import EmptySourceError

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(
        sources,
        "cn_now",
        lambda: real_datetime(2026, 12, 17, 15, 30, 0, tzinfo=cn_tz),
        raising=False,
    )

    # 1) 跨两年窗口 (2018-01-01 ~ 2022-12-31, listing_date=2020-07-20)
    calls_multi: list[str] = []

    def fake_get_multi(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        calls_multi.append(param)
        seg_start = param.split(",")[2]
        if seg_start == "2020-07-20":
            rows = [
                ["2020-07-17", "999.0", "999.0", "999.0", "999.0", "9999"],
                ["2020-07-20", "100.0", "101.0", "102.0", "99.0", "1000"],
                ["2020-07-21", "101.0", "102.0", "103.0", "100.0", "1000"],
            ]
        elif seg_start == "2022-01-01":
            rows = [["2022-01-04", "102.0", "103.0", "104.0", "101.0", "1000"]]
        else:
            rows = []
        return _make_response(json_data={"code": 0, "data": {"sh688256": {"qfqday": rows}}})

    monkeypatch.setattr(sources.requests, "get", fake_get_multi)
    df_multi = sources.fetch_tencent_http_daily(
        "sh688256",
        start_date="2018-01-01",
        end_date="2022-12-31",
        adjust="qfq",
        listing_date="2020-07-20",
    )
    assert len(calls_multi) == 2
    assert calls_multi[0] == "sh688256,day,2020-07-20,2021-12-31,640,qfq"
    assert calls_multi[1] == "sh688256,day,2022-01-01,2022-12-31,640,qfq"
    assert "2020-07-17" not in df_multi["date"].tolist()
    assert df_multi["date"].tolist() == ["2020-07-20", "2020-07-21", "2022-01-04"]
    assert df_multi["close"].tolist() == [101.0, 102.0, 103.0]

    # 2) 单段窗口 (2020-07-17 ~ 2020-07-21, listing_date=2020-07-20)
    calls_single: list[str] = []

    def fake_get_single(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        calls_single.append(param)
        rows = [
            ["2020-07-17", "999.0", "999.0", "999.0", "999.0", "9999"],
            ["2020-07-20", "100.0", "101.0", "102.0", "99.0", "1000"],
            ["2020-07-21", "101.0", "102.0", "103.0", "100.0", "1000"],
        ]
        return _make_response(json_data={"code": 0, "data": {"sh688256": {"qfqday": rows}}})

    monkeypatch.setattr(sources.requests, "get", fake_get_single)
    df_single = sources.fetch_tencent_http_daily(
        "sh688256",
        start_date="2020-07-17",
        end_date="2020-07-21",
        adjust="qfq",
        listing_date="2020-07-20",
    )
    assert calls_single == ["sh688256,day,2020-07-20,2020-07-21,640,qfq"]
    assert "2020-07-17" not in df_single["date"].tolist()
    assert df_single["date"].tolist() == ["2020-07-20", "2020-07-21"]
    assert df_single["close"].tolist() == [101.0, 102.0]

    # 3) 完全上市前窗口 (2018-01-01 ~ 2019-12-31, listing_date=2020-07-20) -> 0 次请求
    calls_zero: list[str] = []
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda url, params=None, **kw: calls_zero.append((params or {}).get("param", ""))
        or _make_response(json_data={"code": 0, "data": {}}),
    )
    with pytest.raises(EmptySourceError, match="有效区间为空"):
        sources.fetch_tencent_http_daily(
            "sh688256",
            start_date="2018-01-01",
            end_date="2019-12-31",
            adjust="qfq",
            listing_date="2020-07-20",
        )
    assert calls_zero == []

    # 4) 纯未来窗口 -> 0 次请求
    with pytest.raises(EmptySourceError, match="有效区间为空"):
        sources.fetch_tencent_http_daily(
            "sh688256",
            start_date="2027-01-01",
            end_date="2027-01-10",
            adjust="qfq",
        )
    assert calls_zero == []

    # 5) 单段已上市但有效区间含交易日却无数据 (adjust="none") -> 抛 EmptySourceError
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: _make_response(json_data={"code": 0, "data": {"sh688256": {"day": []}}}),
    )
    with pytest.raises(EmptySourceError, match="无数据"):
        sources.fetch_tencent_http_daily(
            "sh688256",
            start_date="2020-07-20",
            end_date="2020-07-21",
            adjust="none",
            listing_date="2020-07-20",
        )



def test_baostock_isolated_timeout_retries_and_raises(monkeypatch):
    import importlib.util
    import subprocess
    from local_datasource.providers import baostock_worker

    monkeypatch.setattr(baostock_worker, "_is_mocked_baostock_loaded", lambda: False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(kwargs.get("timeout"))
        raise subprocess.TimeoutExpired(cmd="worker", timeout=kwargs.get("timeout", 1))

    monkeypatch.setattr(baostock_worker.subprocess, "run", fake_run)
    with pytest.raises(TimeoutError, match="timed out"):
        baostock_worker.run_baostock_isolated("daily", {"bs_code": "sh.600519"}, timeout=0.5, retries=1)
    assert len(calls) == 2


def test_fetch_baostock_min_auto_chunks_over_180_days(monkeypatch):
    chunks = []

    def fake_isolated(op, params, **kwargs):
        assert op == "min"
        chunks.append((params["start_date"], params["end_date"]))
        return (
            ["time", "open", "high", "low", "close", "volume", "amount"],
            [[f"{params['start_date'].replace('-', '')}093500000", "10", "11", "9", "10.5", "100", "1000"]],
        )

    monkeypatch.setattr(sources, "run_baostock_isolated", fake_isolated)
    df = sources.fetch_baostock_min("sh.600519", freq="5", start_date="2025-01-01", end_date="2026-01-01")
    assert len(chunks) == 3
    assert len(df) == 3
    assert df["datetime"].is_monotonic_increasing


def test_fetch_tencent_http_daily_no_date_allows_640_rows(monkeypatch):
    base = pd.Timestamp("2024-01-01")
    rows = [[(base + pd.Timedelta(days=i)).strftime("%Y-%m-%d"), "10", "10", "10", "10", "100"] for i in range(640)]
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: _make_response(json_data={"code": 0, "data": {"sh510300": {"day": rows}}}),
    )
    df = sources.fetch_tencent_http_daily("sh510300", start_date=None, end_date=None, adjust="none", run_coverage_guard=False)
    assert len(df) == 640
