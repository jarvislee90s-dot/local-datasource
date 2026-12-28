# tests/test_yahoo.py
"""yahoo provider：联网冒烟 + 离线单测（interval/prepost 透传、自动路由、列展平、深度守卫）。

离线用例全部 monkeypatch ``yf.download``，不连网。
"""
import os
import tempfile
from datetime import datetime, timedelta

import pandas as pd
import pytest

from local_datasource.providers import yahoo as yh
from local_datasource.providers.common import CoverageError
from local_datasource.providers.router import get_router
from local_datasource.providers.yahoo import query_yfinance


def _today(offset: int = 0) -> str:
    return (datetime.now() + timedelta(days=offset)).strftime("%Y-%m-%d")


def _yf_frame(
    dates: list[str],
    index_name: str | None = "Date",
    ticker: str = "AAPL",
    values: list | None = None,
) -> pd.DataFrame:
    """模拟 yfinance(>=0.2.54)单标的下载：(Field, Ticker) 两层列 + Date/Datetime 索引。"""
    idx = pd.DatetimeIndex(pd.to_datetime(dates), name=index_name)
    cols = pd.MultiIndex.from_product([["Open", "High", "Low", "Close", "Volume"], [ticker]])
    rows = values if values is not None else [[100.0, 101.0, 99.0, 100.5, 1000]] * len(dates)
    return pd.DataFrame(rows, index=idx, columns=cols)


def _empty_yf_frame(index_name: str = "Datetime", ticker: str = "AAPL") -> pd.DataFrame:
    idx = pd.DatetimeIndex([], name=index_name)
    cols = pd.MultiIndex.from_product([["Open", "Close"], [ticker]])
    return pd.DataFrame(index=idx, columns=cols, dtype=float)


def _must_not_call(*args, **kwargs):
    raise AssertionError("该路径不应被调用")


def _forbid_akshare(monkeypatch) -> None:
    """禁用 akshare 路径（akshare 1.20.x 的接口名为 stock_us_hist_sina）。"""
    monkeypatch.setattr(yh.ak, "stock_us_hist_sina", _must_not_call, raising=False)


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_yfinance_default_akshare():
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        file_path, preview = query_yfinance("AAPL", period="1y", file_path=path, use_yfinance=False)
        assert os.path.exists(file_path)
        assert "Rows:" in preview
    finally:
        os.unlink(path)


# ---------- interval / prepost 透传 ----------

def test_interval_prepost_passed_to_yf_download(monkeypatch, tmp_path):
    """分钟线自动走 yfinance，interval/prepost/start/end 原样透传给 yf.download。"""
    captured = {}

    def fake_download(ticker, **kwargs):
        captured["ticker"] = ticker
        captured.update(kwargs)
        return _yf_frame([f"{_today(-1)} 09:30:00", f"{_today(-1)} 09:31:00"], index_name="Datetime")

    monkeypatch.setattr(yh.yf, "download", fake_download)
    _forbid_akshare(monkeypatch)
    path, _ = query_yfinance(
        "aapl", file_path=str(tmp_path / "m1.csv"), interval="1m", prepost=True,
        start_date=_today(-1), end_date=_today(),
    )
    assert captured["ticker"] == "AAPL", "ticker 应转大写后下载"
    assert captured["interval"] == "1m"
    assert captured["prepost"] is True
    assert captured["start"] == _today(-1)
    assert captured["end"] == _today(1), "yfinance end 排他，应补一天"
    out = pd.read_csv(path)
    assert out.columns[0] == "datetime", "分钟级时间列应归一为 datetime"
    assert set(out["datetime"].str.slice(0, 10)) == {_today(-1)}, "下载后应按闭区间裁回"


# ---------- 自动路由 ----------

@pytest.mark.parametrize("ticker", ["GC=F", "gc=f", "^GSPC", "EURUSD=X"])
def test_external_market_tickers_auto_route_to_yfinance(monkeypatch, tmp_path, ticker):
    """外盘期货(=F)/指数(^)/外汇(=X) 即使 use_yfinance=False 也走 yfinance（大小写不敏感）。"""
    captured = {}

    def fake_download(t, **kwargs):
        captured["ticker"] = t
        return _yf_frame([_today(-1)])

    monkeypatch.setattr(yh.yf, "download", fake_download)
    _forbid_akshare(monkeypatch)
    query_yfinance(ticker, file_path=str(tmp_path / "x.csv"))
    assert captured["ticker"] == ticker.upper()


def test_market_suffix_must_be_terminal(monkeypatch, tmp_path):
    """=F/=X 仅按后缀匹配：含但非结尾（如 AAPL=FUT）不触发外盘路由。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    called = {}

    def fake_akshare(ticker, start_date, end_date):
        called["ticker"] = ticker
        return pd.DataFrame({
            "date": [_today(-1)], "open": [1.0], "high": [1.1],
            "low": [0.9], "close": [1.0], "volume": [100],
        })

    monkeypatch.setattr(yh, "_query_akshare", fake_akshare)
    query_yfinance("AAPL=FUT", file_path=str(tmp_path / "x.csv"))
    assert called["ticker"] == "AAPL=FUT"


# ---------- 日期参数校验 ----------

@pytest.mark.parametrize("kwargs", [
    {"start_date": _today(-2)},
    {"end_date": _today()},
])
def test_single_sided_dates_rejected(monkeypatch, tmp_path, kwargs):
    """start_date/end_date 单侧传参不得静默忽略，直接报错。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    _forbid_akshare(monkeypatch)
    with pytest.raises(ValueError, match="成对提供"):
        query_yfinance("AAPL", file_path=str(tmp_path / "x.csv"), **kwargs)


def test_start_after_end_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    _forbid_akshare(monkeypatch)
    with pytest.raises(ValueError, match="不能晚于"):
        query_yfinance(
            "AAPL", file_path=str(tmp_path / "x.csv"),
            start_date=_today(), end_date=_today(-2),
        )


@pytest.mark.parametrize("interval,period", [
    ("1m", "1mo"), ("5m", "3mo"), ("15m", "1y"), ("60m", "5y"),
])
def test_minute_period_beyond_window_rejected(monkeypatch, tmp_path, interval, period):
    """分钟线未给日期时 period 超免费深度 → CoverageError（含窗口与补数指引），不撞空表。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    with pytest.raises(CoverageError) as exc_info:
        query_yfinance(
            "AAPL", file_path=str(tmp_path / "x.csv"), interval=interval, period=period,
        )
    msg = str(exc_info.value)
    assert "免费深度" in msg
    assert "补数" in msg


def test_minute_period_within_window_uses_period(monkeypatch, tmp_path):
    """正向对照：分钟线未给日期但 period 在窗口内时正常按 period 下载。"""
    captured = {}

    def fake_download(ticker, **kwargs):
        captured.update(kwargs)
        return _yf_frame([_today(-1)], index_name="Datetime")

    monkeypatch.setattr(yh.yf, "download", fake_download)
    query_yfinance("AAPL", file_path=str(tmp_path / "x.csv"), interval="1m", period="5d")
    assert captured["period"] == "5d"
    assert "start" not in captured


def test_end_date_inclusive_single_day(monkeypatch, tmp_path):
    """end 为排他：内部补一天下载，再按闭区间裁回，单日查询能拿到当天数据。"""
    captured = {}

    def fake_download(ticker, **kwargs):
        captured.update(kwargs)
        # 模拟 yfinance 返回 [start, end+1) 区间：含 start 当天与多补的一天
        return _yf_frame([_today(-1), _today()])

    monkeypatch.setattr(yh.yf, "download", fake_download)
    path, _ = query_yfinance(
        "AAPL", file_path=str(tmp_path / "one.csv"),
        use_yfinance=True, start_date=_today(-1), end_date=_today(-1),
    )
    assert captured["start"] == _today(-1)
    assert captured["end"] == _today(), "单日查询 end 应补一天"
    out = pd.read_csv(path)
    assert out["date"].tolist() == [_today(-1)], "闭区间裁回后只保留当天"


def test_minute_interval_auto_routes_to_yfinance(monkeypatch, tmp_path):
    """interval != 1d 自动走 yfinance，无需显式 use_yfinance。"""
    captured = {}

    def fake_download(ticker, **kwargs):
        captured.update(kwargs)
        return _yf_frame([_today(-1)], index_name="Datetime")

    monkeypatch.setattr(yh.yf, "download", fake_download)
    _forbid_akshare(monkeypatch)
    query_yfinance(
        "AAPL", file_path=str(tmp_path / "m15.csv"), interval="15m", use_yfinance=False,
        start_date=_today(-1), end_date=_today(),
    )
    assert captured["interval"] == "15m"


def test_prepost_auto_routes_to_yfinance(monkeypatch, tmp_path):
    """prepost=True 自动走 yfinance（日线粒度同样生效）。"""
    captured = {}

    def fake_download(ticker, **kwargs):
        captured.update(kwargs)
        return _yf_frame([_today(-1)])

    monkeypatch.setattr(yh.yf, "download", fake_download)
    _forbid_akshare(monkeypatch)
    query_yfinance("AAPL", file_path=str(tmp_path / "pre.csv"), prepost=True, use_yfinance=False)
    assert captured["prepost"] is True
    assert captured["interval"] == "1d"


def test_plain_daily_ticker_still_uses_akshare(monkeypatch, tmp_path):
    """正向对照：普通美股日线 + 默认参数仍走 akshare（自动路由不越界）。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    called = {}

    def fake_akshare(ticker, start_date, end_date):
        called.update(ticker=ticker, start_date=start_date, end_date=end_date)
        return pd.DataFrame({
            "date": [_today(-1), _today()],
            "open": [1.0, 1.1], "high": [1.2, 1.3], "low": [0.9, 1.0],
            "close": [1.0, 1.2], "volume": [100, 110],
        })

    monkeypatch.setattr(yh, "_query_akshare", fake_akshare)
    query_yfinance("AAPL", file_path=str(tmp_path / "d.csv"))
    assert called["ticker"] == "AAPL"
    assert called["start_date"] <= called["end_date"]


# ---------- MultiIndex 展平与时间列归一 ----------

def test_multiindex_columns_flattened_to_field_names(monkeypatch, tmp_path):
    """(Field, Ticker) 两层列取字段层：Close 而非 'Close AAPL'。"""
    monkeypatch.setattr(yh.yf, "download", lambda *a, **k: _yf_frame([_today(-1), _today()]))
    path, _ = query_yfinance("AAPL", file_path=str(tmp_path / "flat.csv"), use_yfinance=True)
    out = pd.read_csv(path)
    assert list(out.columns) == ["date", "Open", "High", "Low", "Close", "Volume"]
    assert not any(" " in str(c) for c in out.columns), "不得残留 'Close AAPL' 式拼接列名"


def test_unnamed_index_normalized_to_date(monkeypatch, tmp_path):
    """reset_index 产生的无名 'index' 列也应归一为 date。"""
    monkeypatch.setattr(yh.yf, "download", lambda *a, **k: _yf_frame([_today(-1)], index_name=None))
    path, _ = query_yfinance("AAPL", file_path=str(tmp_path / "idx.csv"), use_yfinance=True)
    out = pd.read_csv(path)
    assert out.columns[0] == "date"


@pytest.mark.parametrize("index_name,interval,expected", [
    ("date", "1m", "datetime"),
    ("datetime", "1m", "datetime"),
    ("datetime", "1d", "date"),
])
def test_time_column_normalization_case_insensitive(
    monkeypatch, tmp_path, index_name, interval, expected,
):
    """大小写无关识别 date/datetime/index，日线归 date、分钟线归 datetime。"""
    monkeypatch.setattr(
        yh.yf, "download",
        lambda *a, **k: _yf_frame([f"{_today(-1)} 09:30:00"], index_name=index_name),
    )
    path, _ = query_yfinance(
        "AAPL", file_path=str(tmp_path / "case.csv"), use_yfinance=True,
        interval=interval, start_date=_today(-1), end_date=_today(),
    )
    assert pd.read_csv(path).columns[0] == expected


# ---------- 分钟深度守卫 ----------

def test_minute_depth_guard_raises_when_start_outside_coverage(monkeypatch, tmp_path):
    """非空分钟结果：起点同时早于免费窗口与实际最早时间戳 → CoverageError（含源与补数指引）。"""
    monkeypatch.setattr(
        yh.yf, "download",
        lambda *a, **k: _yf_frame([f"{_today(-1)} 09:30:00"], index_name="Datetime"),
    )
    with pytest.raises(CoverageError) as exc_info:
        query_yfinance(
            "AAPL", file_path=str(tmp_path / "guard.csv"),
            interval="5m", start_date=_today(-90), end_date=_today(),
        )
    msg = str(exc_info.value)
    assert "Yahoo Finance" in msg
    assert "补数" in msg


def test_minute_depth_guard_ignores_weekend_gap(monkeypatch, tmp_path):
    """起点在免费窗口内但早于实际最早数据（周末/休市）→ 不误报 CoverageError。"""
    monkeypatch.setattr(
        yh.yf, "download",
        lambda *a, **k: _yf_frame([f"{_today(-1)} 09:30:00"], index_name="Datetime"),
    )
    path, _ = query_yfinance(
        "AAPL", file_path=str(tmp_path / "weekend.csv"),
        interval="5m", start_date=_today(-2), end_date=_today(),
    )
    out = pd.read_csv(path)
    assert out["datetime"].str.slice(0, 10).tolist() == [_today(-1)]


@pytest.mark.parametrize("interval,older_days", [("1m", 30), ("15m", 90), ("60m", 800)])
def test_empty_minute_data_older_than_window_raises_coverage(
    monkeypatch, tmp_path, interval, older_days,
):
    """空结果且起点早于免费深度窗口 → CoverageError 说明窗口与补数，而非裸 No data。"""
    monkeypatch.setattr(yh.yf, "download", lambda *a, **k: _empty_yf_frame())
    with pytest.raises(CoverageError) as exc_info:
        query_yfinance(
            "AAPL", file_path=str(tmp_path / "empty.csv"),
            interval=interval, start_date=_today(-older_days), end_date=_today(),
        )
    msg = str(exc_info.value)
    assert "免费深度" in msg
    assert "补数" in msg


def test_empty_minute_data_within_window_raises_no_data(monkeypatch, tmp_path):
    """空结果但起点在窗口内 → 普通 ValueError（避免把无数据误报成深度不足）。"""
    monkeypatch.setattr(yh.yf, "download", lambda *a, **k: _empty_yf_frame())
    with pytest.raises(ValueError, match="No yfinance data for AAPL"):
        query_yfinance(
            "AAPL", file_path=str(tmp_path / "empty2.csv"),
            interval="1m", start_date=_today(-2), end_date=_today(),
        )


# ---------- 参数校验 ----------

@pytest.mark.parametrize("ticker", ["", "   ", "AAPL MSFT", "AAPL,MSFT"])
def test_multi_ticker_rejected(monkeypatch, tmp_path, ticker):
    """单标的接口：空值/空白分隔/逗号分隔多标的直接报错，且不触发数据源。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    _forbid_akshare(monkeypatch)
    with pytest.raises(ValueError, match="仅支持单个 ticker"):
        query_yfinance(ticker, file_path=str(tmp_path / "bad.csv"))


def test_invalid_interval_raises(monkeypatch, tmp_path):
    """非法 interval 显式报错，且不触发任何数据源。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    _forbid_akshare(monkeypatch)
    with pytest.raises(ValueError, match="Unsupported interval"):
        query_yfinance("AAPL", file_path=str(tmp_path / "bad.csv"), interval="2m")  # type: ignore[arg-type]


# ---------- 多源路由与故障切换 ----------

def test_query_yfinance_daily_auto_falls_back_from_sina_to_yahoo(monkeypatch, tmp_path):
    """use_yfinance=False 时，新浪/东财/腾讯全抛 ConnectionError，回退至 yahoo。"""
    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("upstream down")

    monkeypatch.setattr(yh, "_query_akshare", _fail)
    monkeypatch.setattr(yh, "_query_eastmoney_us", _fail)
    monkeypatch.setattr(yh, "_query_tencent_us", _fail)
    monkeypatch.setattr(
        yh,
        "_query_yfinance",
        lambda *a, **k: pd.DataFrame({
            "date": [_today(-1), _today()],
            "Open": [100.0, 101.0],
            "High": [102.0, 103.0],
            "Low": [99.0, 100.0],
            "Close": [101.0, 102.0],
            "Volume": [1000, 1100],
        }),
    )

    path, summary = query_yfinance("AAPL", file_path=str(tmp_path / "fb_yh.csv"), use_yfinance=False)
    assert os.path.exists(path)
    assert "Source: yahoo (fallback)" in summary


def test_query_yfinance_use_yfinance_true_falls_back_to_stooq_on_rate_limit(monkeypatch, tmp_path):
    """use_yfinance=True 时，_query_yfinance 触发 429 限流，回退至 stooq。"""
    get_router().reset()

    def _rate_limit(*args, **kwargs):
        raise ConnectionError("429 Too Many Requests")

    monkeypatch.setattr(yh, "_query_yfinance", _rate_limit)
    monkeypatch.setattr(
        yh,
        "fetch_stooq_daily",
        lambda *a, **k: pd.DataFrame({
            "date": [_today(-1), _today()],
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [1000, 1100],
        }),
    )

    path, summary = query_yfinance("AAPL", file_path=str(tmp_path / "fb_stooq.csv"), use_yfinance=True)
    assert os.path.exists(path)
    assert "Source: stooq (fallback)" in summary


@pytest.mark.parametrize("ticker", ["^GSPC", "EURUSD=X"])
def test_query_yfinance_foreign_ticker_falls_back_to_stooq(monkeypatch, tmp_path, ticker):
    """外盘指数/外汇在 _query_yfinance 失败时可回退至 Stooq。"""
    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("yfinance unavailable")

    monkeypatch.setattr(yh, "_query_yfinance", _fail)
    monkeypatch.setattr(
        yh,
        "fetch_stooq_daily",
        lambda *a, **k: pd.DataFrame({
            "date": [_today(-1), _today()],
            "open": [1.08, 1.09],
            "high": [1.10, 1.11],
            "low": [1.07, 1.08],
            "close": [1.09, 1.10],
            "volume": [0, 0],
        }),
    )

    path, summary = query_yfinance(ticker, file_path=str(tmp_path / "foreign.csv"))
    assert os.path.exists(path)
    assert "Source: stooq (fallback)" in summary


# ---------- P2 回归测试 ----------

def test_yahoo_minute_old_explicit_dates_zero_upstream_calls(monkeypatch, tmp_path):
    """显式传入过旧分钟起止日期时，应在调用 yf.download 前直接抛 CoverageError（0 次上游调用）。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    with pytest.raises(CoverageError) as exc_info:
        query_yfinance(
            "AAPL",
            file_path=str(tmp_path / "old_explicit.csv"),
            interval="5m",
            start_date=_today(-90),
            end_date=_today(),
        )
    msg = str(exc_info.value)
    assert "Yahoo Finance" in msg
    assert "免费深度" in msg
    assert "补数" in msg


def test_yahoo_minute_1h_1y_period_blocked_by_span_guard_zero_calls(monkeypatch, tmp_path):
    """5m 跨度 > 60 天及 1h 跨度 > 730 天时，被高频前置护栏拦截且 0 次上游调用。"""
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    with pytest.raises(ValueError, match="高频前置护栏"):
        yh.guard_preflight_minute_span("5m", _today(-90), _today())
    with pytest.raises(ValueError, match="高频前置护栏"):
        yh.guard_preflight_minute_span("1h", _today(-800), _today())


def test_eastmoney_us_sends_market_prefixed_secid(monkeypatch, tmp_path):
    """东财美股备源应传带市场前缀的 secid（如 105.AAPL / 106.IBM），而非裸 AAPL。"""
    get_router().reset()
    called_symbols = []

    def _fail(*args, **kwargs):
        raise ConnectionError("upstream down")

    def fake_em_us(symbol, period, start_date, end_date, adjust):
        called_symbols.append(symbol)
        if symbol == "106.IBM":
            return pd.DataFrame({
                "日期": [_today(-1), _today()],
                "开盘": [200.0, 201.0],
                "最高": [202.0, 203.0],
                "最低": [199.0, 200.0],
                "收盘": [201.0, 202.0],
                "成交量": [1000, 1100],
                "换手率": [0.5, 0.6],
            })
        return pd.DataFrame()

    monkeypatch.setattr(yh, "_query_akshare", _fail)
    monkeypatch.setattr(yh.ak, "stock_us_hist_em", fake_em_us, raising=False)

    path, summary = query_yfinance("IBM", file_path=str(tmp_path / "em_us.csv"), use_yfinance=False)
    assert called_symbols == ["105.IBM", "106.IBM"]
    assert all("." in s for s in called_symbols)
    assert "Source: eastmoney (fallback)" in summary
    df = pd.read_csv(path)
    assert df["turnover"].iloc[0] == pytest.approx(0.005)


def test_akshare_empty_data_switches_without_cooling_sina(monkeypatch, tmp_path):
    """美股冷门代码在 _query_akshare 返回空表切源后，不得导致 sina 进入冷却。"""
    get_router().reset()

    monkeypatch.setattr(
        yh.ak,
        "stock_us_hist_sina",
        lambda symbol: pd.DataFrame({"date": []}),
        raising=False,
    )
    monkeypatch.setattr(
        yh,
        "_query_eastmoney_us",
        lambda ticker, start_date, end_date: pd.DataFrame({
            "date": [_today(-1), _today()],
            "open": [10.0, 10.5],
            "high": [11.0, 11.2],
            "low": [9.8, 10.2],
            "close": [10.5, 11.0],
            "volume": [100, 200],
        }),
    )

    path, summary = query_yfinance("OBSCURE", file_path=str(tmp_path / "obscure.csv"), use_yfinance=False)
    assert os.path.exists(path)
    assert "Source: eastmoney (fallback)" in summary
    assert get_router().is_in_cooldown("sina") is False


def test_query_yfinance_daily_swallowed_rate_limit_triggers_yahoo_cooldown(monkeypatch, tmp_path):
    """日线路由路径中 _query_yfinance 遇到 shared._ERRORS 限流时抛 UpstreamRateLimitError 并冷却 yahoo。"""
    from yfinance import shared

    get_router().reset()
    errors_dict: dict[str, str] = {}
    monkeypatch.setattr(shared, "_ERRORS", errors_dict, raising=False)

    def fake_download_rate_limited(ticker, **kwargs):
        errors_dict[ticker] = "YFRateLimitError('Too Many Requests')"
        return pd.DataFrame()

    monkeypatch.setattr(yh.yf, "download", fake_download_rate_limited)
    monkeypatch.setattr(
        yh,
        "fetch_stooq_daily",
        lambda *a, **k: pd.DataFrame({
            "date": [_today(-1), _today()],
            "open": [100.0, 101.0],
            "high": [102.0, 103.0],
            "low": [99.0, 100.0],
            "close": [101.0, 102.0],
            "volume": [1000, 1100],
        }),
    )

    path, summary = query_yfinance("AAPL", file_path=str(tmp_path / "rl.csv"), use_yfinance=True)
    assert os.path.exists(path)
    assert "Source: stooq (fallback)" in summary
    assert get_router().is_in_cooldown("yahoo") is True


def test_yahoo_minute_allow_partial_no_overlap_raises_coverage_error(monkeypatch, tmp_path):
    monkeypatch.setattr(yh.yf, "download", _must_not_call)
    with pytest.raises(CoverageError, match="无交集"):
        query_yfinance(
            "AAPL",
            file_path=str(tmp_path / "no_overlap.csv"),
            interval="5m",
            start_date="2020-01-01",
            end_date="2020-06-01",
            allow_partial=True,
        )


