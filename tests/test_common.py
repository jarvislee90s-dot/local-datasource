# tests/test_common.py
import pandas as pd
import pytest

from local_datasource.providers.common import (
    filter_by_date,
    filter_by_datetime,
    guard_minute_depth,
    require_columns,
    require_minute_range,
    to_compact_date,
    validate_period,
    fetch_tencent_minute,
)


def test_filter_by_date_none_bounds_return_all():
    """边界缺省表示该侧不设限,调用方不再需要拼哨兵日期。"""
    df = pd.DataFrame({"date": ["2026-01-02", "2026-01-05", "2026-01-06"]})
    assert len(filter_by_date(df)) == 3
    assert len(filter_by_date(df, end_date="2026-01-02")) == 1
    assert len(filter_by_date(df, start_date="2026-01-05")) == 2


def test_filter_by_datetime_none_bounds_return_all():
    df = pd.DataFrame({"datetime": ["2026-08-25 09:31:00", "2026-08-26 09:31:00"]})
    assert len(filter_by_datetime(df)) == 2
    assert len(filter_by_datetime(df, start_date="2026-08-26")) == 1


def test_require_minute_range():
    with pytest.raises(ValueError, match="period=min 需提供"):
        require_minute_range(None, "2026-08-27")
    with pytest.raises(ValueError, match="period=min 需提供"):
        require_minute_range("2026-08-25", "")
    require_minute_range("2026-08-25", "2026-08-27")  # 合法不抛


def test_validate_period():
    with pytest.raises(ValueError, match="Unsupported period"):
        validate_period("weekly")
    validate_period("daily")
    validate_period("min")


def test_require_columns():
    """上游列漂移守卫:缺列时报可读错误(缺失列 + 数据源 + 版本指引)。"""
    df = pd.DataFrame({"date": ["2026-01-05"], "close": [1.0]})
    require_columns(df, ["date", "close"], "测试源")  # 列齐不抛
    with pytest.raises(ValueError, match=r"测试源.*缺 \['high'\].*请检查 akshare 版本"):
        require_columns(df, ["date", "high"], "测试源")
    with pytest.raises(ValueError, match="请检查 yfinance 版本"):
        require_columns(df, ["high"], "yfinance 测试源", hint="请检查 yfinance 版本")


def test_filter_by_date_string_column():
    df = pd.DataFrame({"date": ["2026-01-02", "2026-01-05", "2026-01-06"]})
    out = filter_by_date(df, "2026-01-03", "2026-01-06")
    assert out["date"].tolist() == ["2026-01-05", "2026-01-06"]


def test_filter_by_date_chinese_column_and_datetime_input():
    """期货主连的"日期"列,输入可能是 datetime 对象,统一转字符串再过滤。"""
    df = pd.DataFrame({"日期": pd.to_datetime(["2026-01-02", "2026-01-05"])})
    out = filter_by_date(df, "2026-01-03", "2026-01-31", date_col="日期")
    assert out["日期"].tolist() == ["2026-01-05"]


def test_filter_by_datetime_takes_date_part():
    df = pd.DataFrame({"datetime": ["2026-08-25 09:31:00", "2026-08-26 09:31:00"]})
    out = filter_by_datetime(df, "2026-08-26", "2026-08-26")
    assert len(out) == 1


def test_filter_by_datetime_empty_no_columns():
    """源故障时可能返回无列空表 → 返回空表而不是 KeyError。"""
    out = filter_by_datetime(pd.DataFrame(), "2026-01-01", "2026-12-31")
    assert isinstance(out, pd.DataFrame)
    assert out.empty


def test_filter_by_date_empty_no_columns():
    """hk/us 日线源故障时可能返回无列空表 → 返回空表而不是 KeyError。"""
    out = filter_by_date(pd.DataFrame(), "2026-01-01", "2026-12-31")
    assert isinstance(out, pd.DataFrame)
    assert out.empty


def test_guard_minute_depth_ok_when_start_within_coverage():
    df = pd.DataFrame({
        "datetime": [
            "2026-08-25 09:31:00", "2026-08-25 15:00:00",
            "2026-08-26 09:31:00", "2026-08-26 15:00:00",
            "2026-08-27 09:31:00", "2026-08-27 15:00:00",
        ]
    })
    guard_minute_depth(df, "2026-08-25", source="新浪")  # 不抛即通过


def test_guard_minute_depth_raises_with_guidance_when_beyond():
    """请求起点早于数据实际覆盖 → 报错文案含覆盖区间与补数指引。"""
    df = pd.DataFrame({"datetime": ["2026-08-25 09:31:00", "2026-08-27 15:00:00"]})
    with pytest.raises(ValueError, match="分钟数据仅覆盖 2026-08-25 至 2026-08-27.*补数"):
        guard_minute_depth(df, "2026-08-01", source="新浪")


def test_coverage_error_is_precisely_catchable():
    """独立异常类型供消费方精确捕获(quant-chart 契约 §4),同时兼容 except ValueError。"""
    from local_datasource.providers.common import CoverageError
    assert issubclass(CoverageError, ValueError)
    df = pd.DataFrame({"datetime": ["2026-08-25 09:31:00"]})
    with pytest.raises(CoverageError, match=r"2026-08-25.*补数"):
        guard_minute_depth(df, "2026-08-01")


def test_guard_minute_depth_empty_df_noop():
    """空表不在这里报错,交给上层统一 No data。"""
    guard_minute_depth(pd.DataFrame(columns=["datetime"]), "2026-01-01")


def test_guard_minute_depth_weekend_gap_does_not_raise():
    """请求起点到最早时间戳之间全部是周六/周日时，不误报 CoverageError。"""
    # 2026-01-10 是周六, 2026-01-11 是周日, 2026-01-12 是周一
    df = pd.DataFrame({"datetime": ["2026-01-12 09:31:00", "2026-01-12 15:00:00"]})
    guard_minute_depth(df, "2026-01-10", source="新浪")

    # 若包含周五(2026-01-09)，则应报 CoverageError
    from local_datasource.providers.common import CoverageError
    with pytest.raises(CoverageError):
        guard_minute_depth(df, "2026-01-09", source="新浪")


def test_fetch_yahoo_daily_passes_auto_adjust(monkeypatch):
    from local_datasource.providers import common

    captured = {}

    def fake_download(ticker, **kwargs):
        captured["ticker"] = ticker
        captured["kwargs"] = kwargs
        return pd.DataFrame(
            {"Open": [10.0], "High": [11.0], "Low": [9.5], "Close": [10.5], "Volume": [1000]},
            index=pd.to_datetime(["2026-01-05"]),
        ).rename_axis("Date")

    monkeypatch.setattr(common.yf, "download", fake_download)
    df = common.fetch_yahoo_daily("600519.SS", "2026-01-05", "2026-01-06", ["date", "open", "high", "low", "close", "volume"], auto_adjust=True)
    assert captured["kwargs"]["auto_adjust"] is True
    assert len(df) == 1


def test_to_compact_date():
    assert to_compact_date("2026-08-28") == "20260828"
    assert len(to_compact_date(None)) == 8  # 默认今天 YYYYMMDD


def test_fetch_tencent_minute_renames_and_filters(monkeypatch, tmp_path):
    """新浪分钟通用路径:day 列归一为 datetime,按区间过滤。"""
    from local_datasource.providers import common

    fake = pd.DataFrame({
        "day": ["2026-08-25 09:31:00", "2026-08-26 09:31:00", "2026-08-26 15:00:00"],
        "open": [1.0, 1.05, 1.1], "close": [1.0, 1.05, 1.1],
    })
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    out = fetch_tencent_minute("sh600519", freq="1", start_date="2026-08-26", end_date="2026-08-26")
    assert len(out) == 2
    assert "datetime" in out.columns


def test_fetch_tencent_minute_empty_after_filter_raises(monkeypatch):
    from local_datasource.providers import common

    fake = pd.DataFrame({
        "day": ["2026-08-25 09:31:00", "2026-08-25 15:00:00"],
        "open": [1.0, 1.1], "close": [1.0, 1.1],
    })
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    with pytest.raises(ValueError, match="No minute data"):
        fetch_tencent_minute("sh600519", freq="1", start_date="2026-08-29", end_date="2026-08-29")


def test_guard_minute_depth_same_day_truncation_and_tail_gap():
    """同日起点截断与尾部缺段抛 CoverageError；周末尾部与前后有数据时放行。"""
    from local_datasource.providers.common import CoverageError

    # 同日起点截断: 14:55 > 10:30
    df_trunc = pd.DataFrame({"datetime": ["2026-12-07 14:55:00", "2026-12-09 15:00:00"]})
    with pytest.raises(CoverageError, match="补数"):
        guard_minute_depth(df_trunc, "2026-12-07", end_date="2026-12-09")

    # 尾部缺段: 缺 12-08/12-09 工作日
    df_tail = pd.DataFrame({"datetime": ["2026-12-07 09:35:00", "2026-12-07 15:00:00"]})
    with pytest.raises(CoverageError, match="补数"):
        guard_minute_depth(df_tail, "2026-12-07", end_date="2026-12-09")

    # 周末尾部放行: 12-07(周一) ~ 12-13(周日), 补齐 12-07~12-11 每日开收盘
    df_wknd = pd.DataFrame({
        "datetime": [
            "2026-12-07 09:35:00", "2026-12-07 15:00:00",
            "2026-12-08 09:35:00", "2026-12-08 15:00:00",
            "2026-12-09 09:35:00", "2026-12-09 15:00:00",
            "2026-12-10 09:35:00", "2026-12-10 15:00:00",
            "2026-12-11 09:35:00", "2026-12-11 15:00:00",
        ]
    })
    guard_minute_depth(df_wknd, "2026-12-07", end_date="2026-12-13", freq="5")

    # 停牌需独立证据: 无 suspended_days 时中间缺 12-08 抛 CoverageError; 传入 suspended_days={"2026-12-08"} 时放行
    df_halt = pd.DataFrame({
        "datetime": [
            "2026-12-07 09:35:00", "2026-12-07 15:00:00",
            "2026-12-09 09:35:00", "2026-12-09 15:00:00",
        ]
    })
    with pytest.raises(CoverageError, match="缺失交易日"):
        guard_minute_depth(df_halt, "2026-12-07", end_date="2026-12-09", freq="5")
    guard_minute_depth(df_halt, "2026-12-07", end_date="2026-12-09", freq="5", suspended_days={"2026-12-08"})


def test_guard_minute_depth_national_holiday_and_trading_day():
    """2026 国庆法定休市(10-01~10-07)放行，仅 10-08 完整交易日即通过。"""
    from local_datasource.providers.common import is_cn_trading_day

    assert is_cn_trading_day("2026-10-01") is False
    assert is_cn_trading_day("2026-10-07") is False
    assert is_cn_trading_day("2026-10-08") is True
    assert is_cn_trading_day("2025-10-08") is False

    times = pd.date_range("2026-10-08 09:35:00", "2026-10-08 11:30:00", freq="5min").tolist() + \
            pd.date_range("2026-10-08 13:05:00", "2026-10-08 15:00:00", freq="5min").tolist()
    df_oct = pd.DataFrame({"datetime": [t.strftime("%Y-%m-%d %H:%M:%S") for t in times]})
    guard_minute_depth(df_oct, "2026-10-01", end_date="2026-10-08", freq="5")


def test_guard_minute_depth_session_boundaries_and_intraday_live(monkeypatch):
    """按交易时段+粒度校验首尾，盘中实时查询不误报。"""
    from datetime import datetime as real_datetime
    from local_datasource.providers import common
    from local_datasource.providers.common import CoverageError

    # freq="5" 首日 10:25:00 > 09:35:00 → CoverageError
    df_late_start = pd.DataFrame({
        "datetime": ["2026-12-07 10:25:00", "2026-12-09 15:00:00"]
    })
    with pytest.raises(CoverageError, match="补数"):
        guard_minute_depth(df_late_start, "2026-12-07", end_date="2026-12-09", freq="5")

    # freq="5" 已收盘尾日只到 09:35:00 < 14:55:00 → CoverageError
    df_early_tail = pd.DataFrame({
        "datetime": ["2026-12-07 09:35:00", "2026-12-08 15:00:00", "2026-12-09 09:35:00"]
    })
    with pytest.raises(CoverageError, match="补数"):
        guard_minute_depth(df_early_tail, "2026-12-07", end_date="2026-12-09", freq="5")

    # 盘中实时查询: end_date == today 且当前时间 10:30:00，数据到 10:25:00 → 放行
    class FakeDatetime:
        @classmethod
        def now(cls):
            return real_datetime(2026, 12, 9, 10, 30, 0)

        @classmethod
        def strptime(cls, *args, **kwargs):
            return real_datetime.strptime(*args, **kwargs)

    monkeypatch.setattr(common, "datetime", FakeDatetime)
    df_live = pd.DataFrame({
        "datetime": [
            "2026-12-07 09:35:00", "2026-12-07 15:00:00",
            "2026-12-08 09:35:00", "2026-12-08 15:00:00",
            "2026-12-09 09:35:00", "2026-12-09 10:25:00",
        ]
    })
    guard_minute_depth(df_live, "2026-12-07", end_date="2026-12-09", freq="5")


def test_fetch_yahoo_daily_passes_configured_timeout_and_raises_empty_source_error(monkeypatch):
    from local_datasource.config import Config, RoutingConfig
    from local_datasource.providers import common
    from local_datasource.providers.router import EmptySourceError

    captured = {}

    def fake_download(ticker, **kwargs):
        captured["kwargs"] = kwargs
        return pd.DataFrame()

    monkeypatch.setattr(common.yf, "download", fake_download)
    monkeypatch.setattr(common, "load_config", lambda: Config(routing=RoutingConfig(timeout_seconds=9.5)), raising=False)

    with pytest.raises(EmptySourceError, match="不可达"):
        common.fetch_yahoo_daily("600519.SS", "2026-01-05", "2026-01-06", ["date", "close"])

    assert captured["kwargs"]["timeout"] == 9.5


def test_fetch_yahoo_daily_swallowed_rate_limit_and_clears_stale_errors(monkeypatch):
    from yfinance import shared
    from local_datasource.providers import common
    from local_datasource.providers.common import EmptySourceError, UpstreamRateLimitError

    errors_dict: dict[str, str] = {"AAPL": "YFRateLimitError('stale error')"}
    monkeypatch.setattr(shared, "_ERRORS", errors_dict, raising=False)

    # 1) 即使之前有残留 _ERRORS，本次若成功或普通空表，应先清理残留而不误判限流
    monkeypatch.setattr(common.yf, "download", lambda *a, **kw: pd.DataFrame())
    with pytest.raises(EmptySourceError):
        common.fetch_yahoo_daily("AAPL", "2026-01-05", "2026-01-06", ["date", "close"])
    assert "AAPL" not in errors_dict

    # 2) 本次 yf.download 返回空表且写入限流错误 → 抛 UpstreamRateLimitError
    def fake_download_rate_limit(ticker, **kwargs):
        errors_dict[ticker] = "YFRateLimitError('Too Many Requests')"
        return pd.DataFrame()

    monkeypatch.setattr(common.yf, "download", fake_download_rate_limit)
    with pytest.raises(UpstreamRateLimitError, match="限流"):
        common.fetch_yahoo_daily("AAPL", "2026-01-05", "2026-01-06", ["date", "close"])

    # 3) 普通 YFPricesMissingError → 仍抛 EmptySourceError
    def fake_download_missing(ticker, **kwargs):
        errors_dict[ticker] = "YFPricesMissingError('no price data')"
        return pd.DataFrame()

    monkeypatch.setattr(common.yf, "download", fake_download_missing)
    with pytest.raises(EmptySourceError):
        common.fetch_yahoo_daily("AAPL", "2026-01-05", "2026-01-06", ["date", "close"])