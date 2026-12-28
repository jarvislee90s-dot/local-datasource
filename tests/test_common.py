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


def _with_ohlcv(times: list[str], dt_col: str = "datetime") -> pd.DataFrame:
    n = len(times)
    return pd.DataFrame({
        dt_col: times,
        "open": [1.0] * n,
        "high": [1.1] * n,
        "low": [0.9] * n,
        "close": [1.05] * n,
        "volume": [100.0] * n,
    })


def test_fetch_tencent_minute_renames_and_filters(monkeypatch, tmp_path):
    """新浪分钟通用路径:day 列归一为 datetime,按区间过滤。"""
    from local_datasource.providers import common

    slots_26 = common.expected_cn_minute_slots("2026-08-26", "2026-08-26", freq="1")
    days = ["2026-08-25 09:31:00"] + slots_26
    fake = _with_ohlcv(days, dt_col="day")
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    out = fetch_tencent_minute("sh600519", freq="1", start_date="2026-08-26", end_date="2026-08-26")
    assert len(out) == 240
    assert "datetime" in out.columns


def test_fetch_tencent_minute_empty_after_filter_raises(monkeypatch):
    from local_datasource.providers import common

    fake = _with_ohlcv(["2026-08-25 09:31:00", "2026-08-25 15:00:00"], dt_col="day")
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    with pytest.raises(ValueError, match="No minute data"):
        fetch_tencent_minute("sh600519", freq="1", start_date="2026-08-29", end_date="2026-08-29")


def test_guard_minute_depth_same_day_truncation_and_tail_gap():
    """同日起点截断与尾部缺段抛 CoverageError；周末尾部与独立停牌证据放行。"""
    from local_datasource.providers.common import (
        CoverageError,
        expected_cn_minute_slots,
        guard_cn_minute_slots,
    )

    # 同日起点截断: 14:55 > 09:31
    df_trunc = _with_ohlcv(["2026-12-07 14:55:00", "2026-12-09 15:00:00"])
    with pytest.raises(CoverageError, match="补数"):
        guard_cn_minute_slots(df_trunc, "2026-12-07", "2026-12-09")

    # 尾部缺段: 缺 12-08/12-09 工作日
    df_tail = _with_ohlcv(expected_cn_minute_slots("2026-12-07", "2026-12-07", freq="5"))
    with pytest.raises(CoverageError, match="补数"):
        guard_cn_minute_slots(df_tail, "2026-12-07", "2026-12-09", freq="5")

    # 周末尾部放行: 12-07(周一) ~ 12-13(周日), 补齐 12-07~12-11 全部 5m 槽位
    df_wknd = _with_ohlcv(expected_cn_minute_slots("2026-12-07", "2026-12-11", freq="5"))
    guard_cn_minute_slots(df_wknd, "2026-12-07", "2026-12-13", freq="5")

    # 停牌需独立证据: 无 suspended_days 时中间缺 12-08 抛 CoverageError; 传入 suspended_days={"2026-12-08"} 时放行
    halt_slots = (
        expected_cn_minute_slots("2026-12-07", "2026-12-07", freq="5")
        + expected_cn_minute_slots("2026-12-09", "2026-12-09", freq="5")
    )
    df_halt = _with_ohlcv(halt_slots)
    with pytest.raises(CoverageError, match="缺失"):
        guard_cn_minute_slots(df_halt, "2026-12-07", "2026-12-09", freq="5")
    guard_cn_minute_slots(df_halt, "2026-12-07", "2026-12-09", freq="5", suspended_days={"2026-12-08"})


def test_guard_minute_depth_national_holiday_and_trading_day():
    """2026 国庆法定休市(10-01~10-07)放行，仅 10-08 完整交易日即通过。"""
    from local_datasource.providers.common import guard_cn_minute_slots, is_cn_trading_day

    assert is_cn_trading_day("2026-10-01") is False
    assert is_cn_trading_day("2026-10-07") is False
    assert is_cn_trading_day("2026-10-08") is True
    assert is_cn_trading_day("2025-10-08") is False

    times = pd.date_range("2026-10-08 09:35:00", "2026-10-08 11:30:00", freq="5min").tolist() + \
            pd.date_range("2026-10-08 13:05:00", "2026-10-08 15:00:00", freq="5min").tolist()
    df_oct = _with_ohlcv([t.strftime("%Y-%m-%d %H:%M:%S") for t in times])
    guard_cn_minute_slots(df_oct, "2026-10-01", "2026-10-08", freq="5")


def test_guard_minute_depth_session_boundaries_and_intraday_live():
    """按交易时段+粒度校验时间槽，盘中实时查询不误报。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import (
        CoverageError,
        expected_cn_minute_slots,
        guard_cn_minute_slots,
    )

    cn_tz = timezone(timedelta(hours=8))

    # freq="5" 首日 10:25:00 > 09:35:00 → CoverageError
    df_late_start = _with_ohlcv(["2026-12-07 10:25:00", "2026-12-09 15:00:00"])
    with pytest.raises(CoverageError, match="补数"):
        guard_cn_minute_slots(df_late_start, "2026-12-07", "2026-12-09", freq="5")

    # freq="5" 已收盘尾日只到 09:35:00 → CoverageError
    df_early_tail = _with_ohlcv(
        expected_cn_minute_slots("2026-12-07", "2026-12-08", freq="5") + ["2026-12-09 09:35:00"]
    )
    with pytest.raises(CoverageError, match="补数"):
        guard_cn_minute_slots(df_early_tail, "2026-12-07", "2026-12-09", freq="5")

    # 盘中实时查询: end_date == today 且当前时间 10:30:00，数据到 10:30:00 → 放行
    live_now = lambda: real_datetime(2026, 12, 9, 10, 30, 0, tzinfo=cn_tz)
    df_live = _with_ohlcv(
        expected_cn_minute_slots("2026-12-07", "2026-12-09", freq="5", now_fn=live_now)
    )
    guard_cn_minute_slots(df_live, "2026-12-07", "2026-12-09", freq="5", now_fn=live_now)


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


def test_expected_cn_minute_slots_start_vs_end_and_all_freqs():
    """验证 bar_stamp='end' 与 'start' 以及 1m/5m/15m/30m/60m 全粒度精确时间槽（含午休隔离与盘中逻辑）。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import (
        CoverageError,
        expected_cn_minute_slots,
        guard_cn_minute_slots,
    )

    cn_tz = timezone(timedelta(hours=8))
    closed_now = lambda: real_datetime(2026, 12, 8, 16, 0, 0, tzinfo=cn_tz)
    day = "2026-12-07"

    # 1) bar_stamp="end": 各粒度精确槽数与边界
    slots_1m = expected_cn_minute_slots(day, day, freq="1", bar_stamp="end", now_fn=closed_now)
    assert len(slots_1m) == 240
    assert slots_1m[0] == f"{day} 09:31:00"
    assert slots_1m[119] == f"{day} 11:30:00"
    assert slots_1m[120] == f"{day} 13:01:00"
    assert slots_1m[-1] == f"{day} 15:00:00"

    slots_5m_end = expected_cn_minute_slots(day, day, freq="5m", bar_stamp="end", now_fn=closed_now)
    assert len(slots_5m_end) == 48
    assert slots_5m_end[0] == f"{day} 09:35:00"
    assert slots_5m_end[23] == f"{day} 11:30:00"
    assert slots_5m_end[24] == f"{day} 13:05:00"
    assert slots_5m_end[-1] == f"{day} 15:00:00"

    slots_15m = expected_cn_minute_slots(day, day, freq="15", bar_stamp="end", now_fn=closed_now)
    assert len(slots_15m) == 16
    assert slots_15m[0] == f"{day} 09:45:00"
    assert slots_15m[7] == f"{day} 11:30:00"
    assert slots_15m[8] == f"{day} 13:15:00"
    assert slots_15m[-1] == f"{day} 15:00:00"

    slots_30m = expected_cn_minute_slots(day, day, freq="30", bar_stamp="end", now_fn=closed_now)
    assert slots_30m == [
        f"{day} 10:00:00", f"{day} 10:30:00", f"{day} 11:00:00", f"{day} 11:30:00",
        f"{day} 13:30:00", f"{day} 14:00:00", f"{day} 14:30:00", f"{day} 15:00:00",
    ]

    slots_60m_end = expected_cn_minute_slots(day, day, freq="60", bar_stamp="end", now_fn=closed_now)
    assert slots_60m_end == [
        f"{day} 10:30:00", f"{day} 11:30:00", f"{day} 14:00:00", f"{day} 15:00:00",
    ]

    # 2) bar_stamp="start": 各粒度精确槽数与边界
    slots_5m_start = expected_cn_minute_slots(day, day, freq="5", bar_stamp="start", now_fn=closed_now)
    assert len(slots_5m_start) == 48
    assert slots_5m_start[0] == f"{day} 09:30:00"
    assert slots_5m_start[23] == f"{day} 11:25:00"
    assert slots_5m_start[24] == f"{day} 13:00:00"
    assert slots_5m_start[-1] == f"{day} 14:55:00"

    slots_60m_start = expected_cn_minute_slots(day, day, freq="60", bar_stamp="start", now_fn=closed_now)
    assert slots_60m_start == [
        f"{day} 09:30:00", f"{day} 10:30:00", f"{day} 13:00:00", f"{day} 14:00:00",
    ]

    # 3) 午休 11:30-13:00 绝无槽位
    for s in slots_1m:
        hhmm = s[11:16]
        assert not ("11:30" < hhmm < "13:01"), f"午休出现意外槽位: {s}"

    # 4) 盘中 10:30:00 时 bar_stamp="start" 仅要求到 10:25:00 (因为 10:30 的 bar 要 10:35 才结束)
    live_now = lambda: real_datetime(2026, 12, 7, 10, 30, 0, tzinfo=cn_tz)
    live_start = expected_cn_minute_slots(day, day, freq="5", bar_stamp="start", now_fn=live_now)
    assert live_start[-1] == f"{day} 10:25:00"
    live_end = expected_cn_minute_slots(day, day, freq="5", bar_stamp="end", now_fn=live_now)
    assert live_end[-1] == f"{day} 10:30:00"

    # 5) guard_cn_minute_slots 对 60m 完整与缺一槽检验
    guard_cn_minute_slots(_with_ohlcv(slots_60m_end), day, day, freq="60", bar_stamp="end", now_fn=closed_now)
    with pytest.raises(CoverageError, match="补数"):
        guard_cn_minute_slots(_with_ohlcv(slots_60m_end[:-1]), day, day, freq="60", bar_stamp="end", now_fn=closed_now)


def test_guard_cn_minute_slots_returns_cleaned_df_dedups_strips_future_and_rejects_conflict():
    """guard_cn_minute_slots 返回清洗后 DataFrame：精确重复去重、剔除未来/午休/范围外 bar、同槽 OHLCV 冲突抛 SchemaDriftError。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import (
        SchemaDriftError,
        expected_cn_minute_slots,
        guard_cn_minute_slots,
    )
    from local_datasource.providers.schema import SchemaDriftError as SchemaDriftErrorFromSchema

    assert SchemaDriftError is SchemaDriftErrorFromSchema

    cn_tz = timezone(timedelta(hours=8))
    yest = "2026-12-07"
    today = "2026-12-08"
    premarket_now = lambda: real_datetime(2026, 12, 8, 8, 40, 0, tzinfo=cn_tz)

    slots = expected_cn_minute_slots(yest, yest, freq="5")
    assert len(slots) == 48

    base_df = pd.DataFrame({
        "datetime": slots,
        "open": [100.0] * 48,
        "high": [101.0] * 48,
        "low": [99.0] * 48,
        "close": [100.0] * 48,
        "volume": [1000.0] * 48,
    })

    # 1) 完全重复行（含字符串数值 "100" vs 100.0）+ 未来槽 + 午休槽 + 范围外槽 → 均被清洗，返回恰好 48 行
    dup_row = pd.DataFrame({
        "datetime": [slots[0]],
        "open": ["100"],
        "high": ["101.0"],
        "low": [99],
        "close": ["100.00"],
        "volume": [1000],
    })
    extra_rows = pd.DataFrame({
        "datetime": [f"{today} 15:00:00", f"{yest} 12:00:00", "2026-12-04 15:00:00"],
        "open": [100.0, 100.0, 100.0],
        "high": [101.0, 101.0, 101.0],
        "low": [99.0, 99.0, 99.0],
        "close": [100.0, 100.0, 100.0],
        "volume": [1000.0, 1000.0, 1000.0],
    })
    dirty_df = pd.concat([base_df, dup_row, extra_rows], ignore_index=True)
    cleaned = guard_cn_minute_slots(
        dirty_df, yest, today, freq="5", dt_col="datetime", source="新浪", now_fn=premarket_now,
    )
    assert isinstance(cleaned, pd.DataFrame)
    assert len(cleaned) == 48
    assert cleaned["datetime"].tolist() == slots

    # 2) 同槽 OHLCV 冲突 → 立即抛 SchemaDriftError
    conflict_row = pd.DataFrame({
        "datetime": [slots[0]],
        "open": [100.0],
        "high": [101.0],
        "low": [99.0],
        "close": [999.0],
        "volume": [1000.0],
    })
    conflict_df = pd.concat([base_df, conflict_row], ignore_index=True)
    with pytest.raises(SchemaDriftError, match="同时间槽价格冲突"):
        guard_cn_minute_slots(
            conflict_df, yest, yest, freq="5", dt_col="datetime", source="新浪",
        )


def test_expected_cn_minute_slots_2027_verified_and_unverified_warns():
    """2027 年已核实官方休市日；未核实年份(如 2023/2028)回退工作日并附告警而非炸掉。"""
    from local_datasource.providers.common import expected_cn_minute_slots, guard_cn_minute_slots

    assert expected_cn_minute_slots("2027-01-01", "2027-01-01", freq="5") == []
    assert expected_cn_minute_slots("2027-02-08", "2027-02-12", freq="5") == []
    slots_2023 = expected_cn_minute_slots("2023-05-04", "2023-05-04", freq="5")
    assert len(slots_2023) == 48
    df = pd.DataFrame({
        "datetime": slots_2023,
        "open": [10.0] * 48,
        "high": [10.5] * 48,
        "low": [9.5] * 48,
        "close": [10.2] * 48,
        "volume": [100.0] * 48,
    })
    out = guard_cn_minute_slots(df, "2023-05-04", "2023-05-04", freq="5", source="新浪")
    assert len(out) == 48
    assert "2023" in out.attrs.get("coverage_warning", "")


def test_guard_cn_daily_coverage_empty_after_halt_strip_pending_today_no_index_error():
    """P0-1: 剔除停牌行后 out 为空且 expected_days 仅含盘后未更新的 today_sh 时抛 CoverageError 而非 IndexError。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import CoverageError, guard_cn_daily_coverage

    cn_tz = timezone(timedelta(hours=8))
    now_fn = lambda: real_datetime(2026, 12, 28, 16, 0, 0, tzinfo=cn_tz)
    df = pd.DataFrame({
        "date": ["2026-12-25"],
        "open": [10.0], "high": [10.5], "low": [9.5], "close": [10.2], "volume": [100.0],
    })
    with pytest.raises(CoverageError, match="2026-12-28") as exc_info:
        guard_cn_daily_coverage(
            df,
            "2026-12-25",
            "2026-12-28",
            suspended_days={"2026-12-25"},
            now_fn=now_fn,
        )
    assert exc_info.value.soft_partial is False
    assert exc_info.value.partial_df is None


def test_guard_cn_minute_slots_unverified_year_holiday_span_warns_not_raises():
    """P1-4: 未核实年份跨越法定节假日(2023 五一)不误抛 CoverageError，仅附年份告警。"""
    from local_datasource.providers.common import expected_cn_minute_slots, guard_cn_minute_slots

    slots = (
        expected_cn_minute_slots("2023-05-04", "2023-05-04", freq="5")
        + expected_cn_minute_slots("2023-05-05", "2023-05-05", freq="5")
    )
    df = pd.DataFrame({
        "datetime": slots,
        "open": [10.0] * len(slots),
        "high": [10.5] * len(slots),
        "low": [9.5] * len(slots),
        "close": [10.2] * len(slots),
        "volume": [100.0] * len(slots),
    })
    out = guard_cn_minute_slots(df, "2023-05-01", "2023-05-05", freq="5", source="Baostock")
    assert len(out) == len(slots)
    assert "2023" in out.attrs.get("coverage_warning", "")


def test_guard_cn_minute_slots_missing_required_cols_raises_schema_drift():
    """缺少 open/high/low/close/volume 中任意必需列时立即抛 SchemaDriftError。"""
    from local_datasource.providers.common import (
        SchemaDriftError,
        expected_cn_minute_slots,
        guard_cn_minute_slots,
    )

    day = "2026-12-07"
    slots = expected_cn_minute_slots(day, day, freq="5")
    df_missing_vol = pd.DataFrame({
        "datetime": slots,
        "open": [10.0] * len(slots),
        "high": [10.5] * len(slots),
        "low": [9.5] * len(slots),
        "close": [10.2] * len(slots),
    })
    with pytest.raises(SchemaDriftError, match="缺少必需列"):
        guard_cn_minute_slots(df_missing_vol, day, day, freq="5", source="测试源")


def test_guard_cn_minute_slots_writes_cleaned_float_and_allows_zero_vol_and_nan_amount():
    """字符串数值校验通过后写回 float 数值；volume==0 与 amount 缺失/NaN 必须放行；非有限/坏值抛 SchemaDriftError。"""
    from local_datasource.providers.common import (
        SchemaDriftError,
        expected_cn_minute_slots,
        guard_cn_minute_slots,
    )

    day = "2026-12-07"
    slots = expected_cn_minute_slots(day, day, freq="5")
    n = len(slots)

    df_ok = pd.DataFrame({
        "datetime": slots,
        "open": ["10.0"] * n,
        "high": ["10.5"] * n,
        "low": ["9.5"] * n,
        "close": ["10.2"] * n,
        "volume": ["0"] * n,
        "amount": [float("nan")] * n,
    })
    cleaned = guard_cn_minute_slots(df_ok, day, day, freq="5", source="测试源")
    assert len(cleaned) == n
    for col in ("open", "high", "low", "close", "volume"):
        assert pd.api.types.is_numeric_dtype(cleaned[col])
    assert (cleaned["volume"] == 0.0).all()

    df_no_amount = df_ok.drop(columns=["amount"])
    cleaned_no_amt = guard_cn_minute_slots(df_no_amount, day, day, freq="5", source="测试源")
    assert len(cleaned_no_amt) == n

    for bad_val in ("--", "", None, float("nan"), float("inf"), float("-inf")):
        df_bad = df_no_amount.copy()
        df_bad["close"] = df_bad["close"].astype(object)
        df_bad.loc[0, "close"] = bad_val
        with pytest.raises(SchemaDriftError, match="无效或非有限 OHLCV"):
            guard_cn_minute_slots(df_bad, day, day, freq="5", source="测试源")


def test_guard_cn_daily_coverage_core_and_unverified_years():
    """guard_cn_daily_coverage：已核实年份缺日抛 CoverageError、停牌豁免、盘中不强求今日、未核实年份不拿工作日冒充交易日。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import CoverageError, guard_cn_daily_coverage

    cn_tz = timezone(timedelta(hours=8))
    after_close_now = lambda: real_datetime(2026, 12, 9, 15, 10, 0, tzinfo=cn_tz)
    intraday_now = lambda: real_datetime(2026, 12, 9, 14, 30, 0, tzinfo=cn_tz)

    def _daily_df(dates: list[str]) -> pd.DataFrame:
        n = len(dates)
        return pd.DataFrame({
            "date": dates,
            "open": [10.0] * n,
            "high": [10.5] * n,
            "low": [9.5] * n,
            "close": [10.2] * n,
            "volume": [1000.0] * n,
        })

    # 1) 2026-12-07 ~ 2026-12-09 全齐通过
    df_full = _daily_df(["2026-12-07", "2026-12-08", "2026-12-09"])
    out = guard_cn_daily_coverage(
        df_full, "2026-12-07", "2026-12-09", source="tencent", now_fn=after_close_now,
    )
    assert len(out) == 3

    # 2) 缺 2026-12-08 抛 CoverageError，消息含源、缺失数、首个缺失日和补数指引
    df_missing_mid = _daily_df(["2026-12-07", "2026-12-09"])
    with pytest.raises(CoverageError, match=r"tencent.*缺失 1 个已收盘交易日.*首个缺失: 2026-12-08.*补数"):
        guard_cn_daily_coverage(
            df_missing_mid, "2026-12-07", "2026-12-09", source="tencent", now_fn=after_close_now,
        )

    # 3) 停牌独立证据豁免通过
    out_susp = guard_cn_daily_coverage(
        df_missing_mid,
        "2026-12-07",
        "2026-12-09",
        source="tencent",
        suspended_days={"2026-12-08"},
        now_fn=after_close_now,
    )
    assert len(out_susp) == 2

    # 4) 盘中 14:30 (< 15:05) 不强求今日已收盘；仅提供 7、8 日即可通过
    df_intraday = _daily_df(["2026-12-07", "2026-12-08"])
    out_intraday = guard_cn_daily_coverage(
        df_intraday, "2026-12-07", "2026-12-09", source="tencent", now_fn=intraday_now,
    )
    assert len(out_intraday) == 2

    # 5) 收盘后 15:10 (>= 15:05) 缺今日 2026-12-09 则抛 CoverageError
    with pytest.raises(CoverageError, match="2026-12-09"):
        guard_cn_daily_coverage(
            df_intraday, "2026-12-07", "2026-12-09", source="tencent", now_fn=after_close_now,
        )

    # 6) 未核实年份(如 2022)绝不拿工作日冒充交易日
    df_2022 = _daily_df(["2022-01-04"])
    out_2022 = guard_cn_daily_coverage(
        df_2022, "2022-01-03", "2022-01-07", source="tencent", now_fn=after_close_now,
    )
    assert len(out_2022) == 1

    # 7) 上市日期裁剪：listing_date="2026-12-08" 时不要求 2026-12-07
    df_ipo = _daily_df(["2026-12-08", "2026-12-09"])
    out_ipo = guard_cn_daily_coverage(
        df_ipo,
        "2026-12-07",
        "2026-12-09",
        source="tencent",
        listing_date="2026-12-08",
        now_fn=after_close_now,
    )
    assert len(out_ipo) == 2

    # 8) 空表或缺少 start/end 直接返回 df
    empty_df = pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"])
    assert guard_cn_daily_coverage(empty_df, "2026-12-07", "2026-12-09").empty
    assert len(guard_cn_daily_coverage(df_missing_mid, None, "2026-12-09")) == 2


def test_build_cn_daily_expected_plan_strips_pre_ipo_and_distinguishes_verified():
    """CnDailyExpectedPlan 统一计算有效区间，裁掉上市前脏行，并区分未核实 vs 已确认缺失。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import (
        CnDailyExpectedPlan,
        CoverageError,
        build_cn_daily_expected_plan,
        guard_cn_daily_coverage,
    )

    cn_tz = timezone(timedelta(hours=8))
    after_close_now = lambda: real_datetime(2026, 12, 9, 15, 10, 0, tzinfo=cn_tz)

    plan = build_cn_daily_expected_plan(
        "2026-11-09",
        "2026-11-12",
        listing_date="2026-11-10",
        verified_trading_days={"2026-11-10", "2026-11-11", "2026-11-12"},
        now_fn=after_close_now,
    )
    assert isinstance(plan, CnDailyExpectedPlan)
    assert plan.effective_start == "2026-11-10"
    assert plan.closed_end == "2026-11-12"
    assert plan.expected_days == ("2026-11-10", "2026-11-11", "2026-11-12")
    assert plan.listing_date == "2026-11-10"
    assert plan.verified_trading_days == frozenset({"2026-11-10", "2026-11-11", "2026-11-12"})

    # 混入上市前脏行 2026-11-09 时，必须被彻底裁掉
    dirty_df = pd.DataFrame({
        "date": ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12"],
        "open": [999.0, 10.0, 11.0, 12.0],
        "high": [999.0, 10.5, 11.5, 12.5],
        "low": [999.0, 9.5, 10.5, 11.5],
        "close": [999.0, 10.2, 11.2, 12.2],
        "volume": [9999.0, 1000.0, 1000.0, 1000.0],
    })
    cleaned = guard_cn_daily_coverage(
        dirty_df,
        "2026-11-09",
        "2026-11-12",
        source="sina",
        expected_plan=plan,
    )
    assert cleaned["date"].tolist() == ["2026-11-10", "2026-11-11", "2026-11-12"]

    # 区分未核实 vs 已确认缺失
    gap_df = dirty_df.iloc[[1, 3]].copy()
    with pytest.raises(CoverageError, match="已确认应有交易但缺失"):
        guard_cn_daily_coverage(gap_df, "2026-11-09", "2026-11-12", source="sina", expected_plan=plan)

    unverified_plan = build_cn_daily_expected_plan(
        "2026-11-10",
        "2026-11-12",
        now_fn=after_close_now,
    )
    with pytest.raises(CoverageError, match="个券交易状态未核实"):
        guard_cn_daily_coverage(gap_df, "2026-11-10", "2026-11-12", source="sina", expected_plan=unverified_plan)


def test_guard_cn_daily_coverage_strips_full_day_halts_without_deleting_unverified_or_intraday():
    """excluded_full_day_halts 剔除可信全日停牌脏行，不误删未核实年份/盘中未收盘数据，全被剔除变空时抛错不返回空表。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import (
        CoverageError,
        EmptySourceError,
        build_cn_daily_expected_plan,
        guard_cn_daily_coverage,
    )

    cn_tz = timezone(timedelta(hours=8))
    after_close_now = lambda: real_datetime(2026, 8, 28, 15, 10, 0, tzinfo=cn_tz)
    intraday_now = lambda: real_datetime(2026, 8, 28, 14, 30, 0, tzinfo=cn_tz)

    # 1) 2026-08-21 ~ 2026-08-28 含 08-24~08-27 全日停牌，plan 保留 excluded_full_day_halts
    plan = build_cn_daily_expected_plan(
        "2026-08-21",
        "2026-08-28",
        suspended_days={"2026-08-24", "2026-08-25", "2026-08-26", "2026-08-27"},
        verified_trading_days={"2026-08-21", "2026-08-28"},
        now_fn=after_close_now,
    )
    assert plan.excluded_full_day_halts == frozenset({"2026-08-24", "2026-08-25", "2026-08-26", "2026-08-27"})
    assert plan.expected_days == ("2026-08-21", "2026-08-28")

    # 混入 08-24 停牌脏行 → 剔除后仅剩 08-21 与 08-28
    dirty_df = pd.DataFrame({
        "date": ["2026-08-21", "2026-08-24", "2026-08-28"],
        "open": [4.0, 999.0, 4.4],
        "high": [4.1, 999.0, 4.5],
        "low": [3.9, 999.0, 4.2],
        "close": [4.05, 999.0, 4.45],
        "volume": [10000.0, 0.0, 20000.0],
    })
    cleaned = guard_cn_daily_coverage(
        dirty_df, "2026-08-21", "2026-08-28", source="sina", expected_plan=plan,
    )
    assert cleaned["date"].tolist() == ["2026-08-21", "2026-08-28"]
    assert 999.0 not in cleaned["close"].tolist()

    # 2) 当日盘中未收盘数据（14:30）不在 expected_days 内，绝不被误删
    intraday_plan = build_cn_daily_expected_plan(
        "2026-08-21",
        "2026-08-28",
        suspended_days={"2026-08-24", "2026-08-25", "2026-08-26", "2026-08-27"},
        verified_trading_days={"2026-08-21"},
        now_fn=intraday_now,
    )
    assert "2026-08-28" not in intraday_plan.expected_days
    cleaned_intraday = guard_cn_daily_coverage(
        dirty_df, "2026-08-21", "2026-08-28", source="sina", expected_plan=intraday_plan,
    )
    assert cleaned_intraday["date"].tolist() == ["2026-08-21", "2026-08-28"]

    # 3) 未核实年份（如 2024）expected_days 为空，但有效行情不被误删，同时停牌脏行仍被剔除
    plan_2024 = build_cn_daily_expected_plan(
        "2024-05-06",
        "2024-05-08",
        suspended_days={"2024-05-07"},
        now_fn=after_close_now,
    )
    assert plan_2024.expected_days == ()
    df_2024 = pd.DataFrame({
        "date": ["2024-05-06", "2024-05-07", "2024-05-08"],
        "open": [10.0, 999.0, 10.2],
        "high": [10.1, 999.0, 10.3],
        "low": [9.9, 999.0, 10.1],
        "close": [10.0, 999.0, 10.2],
        "volume": [1000.0, 0.0, 1100.0],
    })
    cleaned_2024 = guard_cn_daily_coverage(
        df_2024, "2024-05-06", "2024-05-08", source="sina", expected_plan=plan_2024,
    )
    assert cleaned_2024["date"].tolist() == ["2024-05-06", "2024-05-08"]

    # 4) 剔除后变空：expected_days 非空 → 抛 CoverageError；expected_days 为空 → 抛 EmptySourceError
    only_halt_df = dirty_df.iloc[[1]].copy()
    with pytest.raises(CoverageError, match="已确认应有交易但缺失"):
        guard_cn_daily_coverage(
            only_halt_df, "2026-08-21", "2026-08-28", source="sina", expected_plan=plan,
        )

    only_halt_2024 = df_2024.iloc[[1]].copy()
    with pytest.raises(EmptySourceError, match="剔除上市前/全日停牌行后无有效行情"):
        guard_cn_daily_coverage(
            only_halt_2024, "2024-05-06", "2024-05-08", source="sina", expected_plan=plan_2024,
        )


def test_guard_cn_daily_coverage_verifies_per_date_not_whole_ticker():
    """verified_trading_days 按日期精确判断：仅当缺失日全部在 verified_trading_days 内时才报'已确认应有交易'。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import (
        CoverageError,
        build_cn_daily_expected_plan,
        guard_cn_daily_coverage,
    )

    cn_tz = timezone(timedelta(hours=8))
    after_close_now = lambda: real_datetime(2026, 4, 30, 15, 10, 0, tzinfo=cn_tz)

    # 仅 04-28 与 04-30 有独立交易日证据，04-29 未被覆盖
    plan_partial = build_cn_daily_expected_plan(
        "2026-04-28",
        "2026-04-30",
        listing_date="1992-03-27",
        verified_trading_days={"2026-04-28", "2026-04-30"},
        now_fn=after_close_now,
    )
    df_missing_29 = pd.DataFrame({
        "date": ["2026-04-28", "2026-04-30"],
        "open": [4.1, 4.2],
        "high": [4.2, 4.3],
        "low": [4.0, 4.1],
        "close": [4.15, 4.25],
        "volume": [1000.0, 1200.0],
    })
    with pytest.raises(CoverageError, match="个券交易状态未核实"):
        guard_cn_daily_coverage(
            df_missing_29, "2026-04-28", "2026-04-30", source="sina", expected_plan=plan_partial,
        )

    # 若缺失日 04-29 在 verified_trading_days 内，才报"已确认应有交易但缺失"
    plan_confirmed = build_cn_daily_expected_plan(
        "2026-04-28",
        "2026-04-30",
        listing_date="1992-03-27",
        verified_trading_days={"2026-04-28", "2026-04-29", "2026-04-30"},
        now_fn=after_close_now,
    )
    with pytest.raises(CoverageError, match="已确认应有交易但缺失"):
        guard_cn_daily_coverage(
            df_missing_29, "2026-04-28", "2026-04-30", source="sina", expected_plan=plan_confirmed,
        )

    # 多个缺失日（缺 04-29 与 04-30）时，只要有一个缺失日未被覆盖，仍报"个券交易状态未核实"
    df_only_28 = df_missing_29.iloc[[0]].copy()
    with pytest.raises(CoverageError, match="个券交易状态未核实"):
        guard_cn_daily_coverage(
            df_only_28, "2026-04-28", "2026-04-30", source="sina", expected_plan=plan_partial,
        )


def test_guard_cn_daily_coverage_ohlcv_quality_dedup_conflict_and_unverified_year():
    """guard_cn_daily_coverage：缺必需列、不可解析日期、非有限 OHLCV、同日冲突抛 SchemaDriftError；精确去重与未核实年份坏值拦截。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers.common import SchemaDriftError, guard_cn_daily_coverage

    cn_tz = timezone(timedelta(hours=8))
    after_close_now = lambda: real_datetime(2026, 12, 10, 15, 10, 0, tzinfo=cn_tz)

    base_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": [101.0, 102.0, 103.0],
        "volume": [0.0, 1000.0, 1200.0],
    })

    # 1) 缺少必需列
    with pytest.raises(SchemaDriftError, match="缺少必需列"):
        guard_cn_daily_coverage(
            base_df.drop(columns=["volume"]), "2026-12-07", "2026-12-09",
            source="sina", now_fn=after_close_now,
        )

    # 2) 不可解析日期
    bad_date_df = base_df.copy()
    bad_date_df.loc[1, "date"] = "not-a-date"
    with pytest.raises(SchemaDriftError, match="无法解析的日期"):
        guard_cn_daily_coverage(
            bad_date_df, "2026-12-07", "2026-12-09",
            source="sina", now_fn=after_close_now,
        )

    # 3) 非有限或非数值 OHLCV（"--", None, NaN, inf, -inf）
    for bad_val in ("--", None, float("nan"), float("inf"), float("-inf")):
        bad_df = base_df.copy()
        bad_df["close"] = bad_df["close"].astype(object)
        bad_df.loc[1, "close"] = bad_val
        with pytest.raises(SchemaDriftError, match="无效或非有限 OHLCV"):
            guard_cn_daily_coverage(
                bad_df, "2026-12-07", "2026-12-09",
                source="sina", now_fn=after_close_now,
            )

    # 4) 同日行情冲突（绝不 keep="last"）
    conflict_df = pd.concat([base_df, base_df.iloc[[1]].assign(close=999.0)], ignore_index=True)
    with pytest.raises(SchemaDriftError, match="同日行情冲突"):
        guard_cn_daily_coverage(
            conflict_df, "2026-12-07", "2026-12-09",
            source="sina", now_fn=after_close_now,
        )

    # 5) 完全相同的重复行精确去重 + 合法 volume=0 + 可选列 amount=NaN 放行
    dup_df = pd.concat([base_df, base_df.iloc[[1]]], ignore_index=True)
    dup_df["amount"] = float("nan")
    cleaned = guard_cn_daily_coverage(
        dup_df, "2026-12-07", "2026-12-09",
        source="sina", now_fn=after_close_now,
    )
    assert len(cleaned) == 3
    assert cleaned["date"].tolist() == ["2026-12-07", "2026-12-08", "2026-12-09"]
    assert cleaned.loc[0, "volume"] == 0.0

    # 6) 未核实年份（2023）坏值不被提前返回放过
    df_2023_bad = pd.DataFrame({
        "date": ["2023-05-08", "2023-05-09", "2023-05-10"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": [101.0, float("inf"), 103.0],
        "volume": [1000.0, 1000.0, 1000.0],
    })
    with pytest.raises(SchemaDriftError, match="无效或非有限 OHLCV"):
        guard_cn_daily_coverage(
            df_2023_bad, "2023-05-08", "2023-05-10",
            source="sina", now_fn=after_close_now,
        )


