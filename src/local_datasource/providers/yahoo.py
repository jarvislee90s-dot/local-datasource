"""Yahoo Finance 风格的美股/全球资产数据 provider。

默认使用 akshare 的美股日线接口（免 key、在当前网络更稳定）；
设置 ``use_yfinance=True``、请求分钟线/盘前盘后，或标的是外盘期货/指数/外汇
（``GC=F``、``EURUSD=X``、``^GSPC`` 等）时自动走 yfinance。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

import akshare as ak
import pandas as pd
import yfinance as yf

from local_datasource.config import load_config
from local_datasource.formatters import format_csv_output
from local_datasource.providers.ak_compat import call_ak
from local_datasource.providers.common import (
    CoverageError,
    UpstreamRateLimitError,
    _is_yf_rate_limit_error,
    download_yahoo_with_errors,
    guard_minute_depth,
)
from local_datasource.providers.router import EmptySourceError, SourceCandidate, get_router
from local_datasource.providers.schema import (
    guard_preflight_minute_span,
    map_direct,
    map_transform,
    scale_turnover_pct_to_ratio,
    to_stooq_symbol,
)
from local_datasource.providers.sources import (
    fetch_eastmoney_us_daily,
    fetch_stooq_daily,
    fetch_tencent_http_daily,
)


Period = Literal["1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max"]
Interval = Literal["1m", "5m", "15m", "30m", "60m", "1h", "1d"]

_VALID_INTERVALS = ("1m", "5m", "15m", "30m", "60m", "1h", "1d")

# yfinance 免费层分钟线深度窗口（天）：1m 约 7 天，5/15/30m 约 60 天，60m/1h 约 730 天
_MINUTE_WINDOW_DAYS = {"1m": 7, "5m": 60, "15m": 60, "30m": 60, "60m": 730, "1h": 730}

# period 到近似天数的映射，用于 akshare 默认路径的日期过滤
_PERIOD_DAYS = {
    "1d": 1,
    "5d": 5,
    "1mo": 30,
    "3mo": 90,
    "6mo": 180,
    "1y": 365,
    "2y": 730,
    "5y": 1825,
    "10y": 3650,
    "max": 36500,
}


_EM_CN_COLS: dict[str, str] = {
    "日期": "date",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
    "振幅": "amplitude",
    "涨跌幅": "pct_chg",
    "涨跌额": "chg",
    "换手率": "turnover",
}


def _period_to_dates(period: Period, end_date: datetime | None = None) -> tuple[str, str]:
    """将 period 转换为 ``(start_date, end_date)`` 日期字符串。"""
    end = end_date or datetime.now()
    days = _PERIOD_DAYS.get(period, 365)
    start = end - timedelta(days=days)
    return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")


def _query_akshare(ticker: str, start_date: str, end_date: str) -> pd.DataFrame:
    """通过 akshare 获取美股日线数据并按日期过滤。"""
    df = call_ak(ak, "stock_us_hist_sina", "stock_us_daily", symbol=ticker.upper())
    if df is None or df.empty:
        raise EmptySourceError(f"No akshare data for {ticker}")
    df = df[(df["date"] >= start_date) & (df["date"] <= end_date)].copy()
    if df.empty:
        raise EmptySourceError(f"No akshare data for {ticker}")
    return df


def _query_eastmoney_us(ticker: str, start_date: str, end_date: str) -> pd.DataFrame:
    """通过 akshare 东财美股日线接口获取数据并映射为规范 schema。"""
    df = fetch_eastmoney_us_daily(
        ticker,
        start_date=start_date,
        end_date=end_date,
        adjust="qfq",
    )
    return map_transform(
        df,
        "stock_daily",
        rename=_EM_CN_COLS,
        transforms=[scale_turnover_pct_to_ratio],
        start_date=start_date,
        end_date=end_date,
    )


def _query_tencent_us(ticker: str, start_date: str, end_date: str) -> pd.DataFrame:
    """通过腾讯 HTTP 美股日线接口获取数据并映射为规范 schema。"""
    df = fetch_tencent_http_daily(
        f"us{ticker.upper()}",
        start_date=start_date,
        end_date=end_date,
        adjust="qfq",
    )
    return map_direct(
        df,
        "stock_daily",
        start_date=start_date,
        end_date=end_date,
    )


def _stooq_symbol_and_schema(ticker: str) -> tuple[str, str]:
    """根据代码特征返回 (Stooq 代码, 规范 schema 名)。"""
    upper = str(ticker or "").strip().upper()
    if upper.endswith("=X"):
        return to_stooq_symbol(ticker, "fx"), "fx_daily"
    if upper.startswith("^") or upper.endswith("=F"):
        return upper.lower(), "global_index_daily"
    return to_stooq_symbol(ticker, "us"), "stock_daily"


def _query_stooq_daily(ticker: str, start_date: str, end_date: str) -> pd.DataFrame:
    """通过 Stooq 获取日线数据并映射为规范 schema。"""
    stooq_sym, schema_name = _stooq_symbol_and_schema(ticker)
    df = fetch_stooq_daily(stooq_sym, start_date=start_date, end_date=end_date)
    return map_direct(
        df,
        schema_name,
        start_date=start_date,
        end_date=end_date,
    )


def _normalize_ticker(ticker: str) -> str:
    """单标的校验：空值、含空白或逗号（多标的）时报错，返回 strip 后的 ticker。"""
    text = str(ticker or "").strip()
    if not text or any(ch.isspace() for ch in text) or "," in text:
        raise ValueError("query_yfinance 仅支持单个 ticker（不支持空值、空白分隔或逗号分隔的多标的）")
    return text


def _is_foreign_ticker(ticker: str) -> bool:
    """判断是否为外盘指数（^）、期货（=F）或外汇（=X）符号。"""
    upper = str(ticker or "").strip().upper()
    return upper.startswith("^") or upper.endswith(("=F", "=X"))


def _needs_yfinance(ticker: str, use_yfinance: bool, interval: Interval, prepost: bool) -> bool:
    """自动路由判定：显式要求、分钟线、盘前盘后，或外盘期货/外汇/指数代码。

    外盘特征按大小写不敏感匹配：Yahoo 期货后缀 ``=F``、外汇后缀 ``=X``、
    指数前缀 ``^``（如 ``GC=F``/``EURUSD=X``/``^GSPC``）；后缀必须位于末尾。
    """
    if use_yfinance or interval != "1d" or prepost:
        return True
    return _is_foreign_ticker(ticker)


def _query_yfinance(
    ticker: str,
    period: Period,
    start_date: str | None,
    end_date: str | None,
    interval: Interval = "1d",
    prepost: bool = False,
) -> pd.DataFrame:
    """通过 yfinance 下载数据（日线/分钟线、可选盘前盘后），空表交上层判定。

    yfinance 的 ``end`` 为排他区间：显式传起止日期时补一天下载，再按
    ``[start_date, end_date]`` 闭区间裁回，保证单日查询能拿到当天数据。
    """
    kwargs: dict = {"progress": False, "interval": interval, "prepost": prepost}
    timeout = float(load_config().routing.timeout_seconds)
    if timeout > 0:
        kwargs["timeout"] = timeout
    if start_date and end_date:
        kwargs["start"] = start_date
        # yfinance 的 end 为排他区间：补一天下载，再按 [start, end] 闭区间裁回
        end_exclusive = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
        kwargs["end"] = end_exclusive.strftime("%Y-%m-%d")
    else:
        kwargs["period"] = period

    df, err = download_yahoo_with_errors(ticker.upper(), **kwargs)
    if df is None or df.empty:
        if _is_yf_rate_limit_error(err):
            raise UpstreamRateLimitError(
                f"Yahoo Finance({ticker})限流/网络故障: {err}。该源在当前网络不可达,请检查网络/代理后重试"
            )
        return pd.DataFrame()

    # yfinance 单标的也返回 (Field, Ticker) 两层列索引：取字段层（Close 而非 Close AAPL）
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df = df.reset_index()
    # 时间索引列名随粒度变化（Date/Datetime/无名 index），大小写无关归一为 date/datetime
    time_col = "date" if interval == "1d" else "datetime"
    if len(df.columns) and str(df.columns[0]).lower() in ("date", "datetime", "index"):
        df = df.rename(columns={df.columns[0]: time_col})
    # 排他 end 多补的那一天（及越界行）按闭区间裁掉
    if start_date and end_date and not df.empty and time_col in df.columns:
        days = pd.to_datetime(df[time_col]).dt.strftime("%Y-%m-%d")
        df = df[(days >= start_date) & (days <= end_date)].copy()
    return df


def _raise_empty_yfinance(ticker: str, start_date: str | None, interval: Interval) -> None:
    """空结果：分钟线先判定是否超出 yfinance 免费深度窗口，给覆盖范围与补数指引。"""
    if interval != "1d" and start_date:
        window = _MINUTE_WINDOW_DAYS[interval]
        window_start = (datetime.now() - timedelta(days=window)).strftime("%Y-%m-%d")
        if start_date < window_start:
            raise CoverageError(
                f"{interval} 分钟数据 Yahoo Finance 免费深度仅约 {window} 天"
                f"（{window_start} 至今天），请求起点 {start_date} 更早；"
                f"请收窄起止日期、改用日线，或从 Wind/终端导出 Excel 提供补数"
            )
    raise ValueError(f"No yfinance data for {ticker}")


def query_yfinance(
    ticker: str,
    period: Period = "1y",
    file_path: str = "",
    start_date: str | None = None,
    end_date: str | None = None,
    use_yfinance: bool = False,
    interval: Interval = "1d",
    prepost: bool = False,
    allow_partial: bool | None = None,
) -> tuple[str, str]:
    """查询美股/全球资产历史价格并输出 CSV。

    参数:
        ticker: 资产代码（美股/ETF/外盘期货 ``GC=F``/外汇 ``EURUSD=X``/指数 ``^GSPC``）
        period: 时间跨度
        file_path: 输出 CSV 路径
        start_date / end_date: 可选的显式日期范围
        use_yfinance: 是否使用 yfinance，默认 False（使用 akshare）
        interval: K 线粒度，默认 1d；分钟粒度（1m/5m/15m/30m/60m/1h）自动走 yfinance
        prepost: 是否包含盘前盘后时段（仅 yfinance），默认 False；True 时自动走 yfinance
        allow_partial: 覆盖不足时是否收窄至 Yahoo 免费窗口并返回可用数据 + Warning
    """
    if interval not in _VALID_INTERVALS:
        raise ValueError(f"Unsupported interval: {interval}, use one of {list(_VALID_INTERVALS)}")
    ticker = _normalize_ticker(ticker)

    if bool(start_date) != bool(end_date):
        raise ValueError("start_date 与 end_date 需成对提供")
    if start_date and end_date and start_date > end_date:
        raise ValueError("start_date 不能晚于 end_date")

    eff_partial = (
        bool(allow_partial)
        if allow_partial is not None
        else bool(load_config().routing.allow_partial)
    )
    partial_warning: str | None = None
    req_start, req_end = start_date, end_date

    if interval != "1d":
        if start_date and end_date:
            eff_start, eff_end = start_date, end_date
        else:
            eff_start, eff_end = _period_to_dates(period)

        window = _MINUTE_WINDOW_DAYS[interval]
        window_start = (datetime.now() - timedelta(days=window)).strftime("%Y-%m-%d")
        period_days = _PERIOD_DAYS.get(period, 365) if not start_date else 0
        if eff_start < window_start or (not start_date and period_days > window):
            if not eff_partial:
                raise CoverageError(
                    f"{interval} 分钟数据 Yahoo Finance 免费深度仅约 {window} 天"
                    f"（{window_start} 至今天），请求起点 {eff_start} 更早；"
                    f"请收窄起止日期、改用日线，或从 Wind/终端导出 Excel 提供补数"
                )
            if window_start > eff_end:
                raise CoverageError(
                    f"{interval} 分钟数据 Yahoo Finance 免费深度仅约 {window} 天"
                    f"（{window_start} 至今天），请求区间 {eff_start} ~ {eff_end} 与免费窗口无交集；"
                    f"请改用日线或从 Wind/终端导出 Excel 提供补数"
                )
            req_start = window_start
            req_end = eff_end
            partial_warning = (
                f"partial coverage ({window_start} ~ {eff_end}, source=yahoo): "
                f"Yahoo Finance {interval} 免费深度仅约 {window} 天，请求起点 {eff_start} 早于免费窗口"
            )
            eff_start = window_start

        guard_preflight_minute_span(interval, eff_start, eff_end)

    if interval != "1d" or prepost:
        df = _query_yfinance(ticker, period, req_start, req_end, interval, prepost)
        if df.empty:
            _raise_empty_yfinance(ticker, req_start, interval)
        if interval != "1d" and req_start and "datetime" in df.columns:
            window = _MINUTE_WINDOW_DAYS[interval]
            window_start = (datetime.now() - timedelta(days=window)).strftime("%Y-%m-%d")
            earliest = pd.to_datetime(df["datetime"]).min().strftime("%Y-%m-%d")
            latest = pd.to_datetime(df["datetime"]).max().strftime("%Y-%m-%d")
            # 仅当请求起点同时早于免费窗口与数据实际最早时间戳时才报错：
            # 起点在窗口内但早于 earliest（周末/休市）属正常，不误报 CoverageError。
            if req_start < window_start and req_start < earliest:
                if eff_partial:
                    partial_warning = (
                        f"partial coverage ({earliest} ~ {latest}, source=yahoo): "
                        f"请求起点 {req_start} 早于实际覆盖"
                    )
                else:
                    guard_minute_depth(df, req_start, dt_col="datetime", source="Yahoo Finance")
            elif partial_warning is not None:
                partial_warning = (
                    f"partial coverage ({earliest} ~ {latest}, source=yahoo): "
                    f"Yahoo Finance {interval} 免费深度仅约 {window} 天，已截断至可用区间"
                )
        return format_csv_output(df, file_path, source_label="yahoo", warning=partial_warning)

    if start_date and end_date:
        s, e = start_date, end_date
    else:
        s, e = _period_to_dates(period)

    yahoo_cand = SourceCandidate(
        vendor="yahoo",
        region="overseas",
        fetcher=lambda: _query_yfinance(ticker, period, start_date, end_date, interval, prepost),
    )
    stooq_cand = SourceCandidate(
        vendor="stooq",
        region="overseas",
        fetcher=lambda: _query_stooq_daily(ticker, s, e),
    )
    sina_cand = SourceCandidate(
        vendor="sina",
        region="cn",
        fetcher=lambda: _query_akshare(ticker, s, e),
    )
    em_cand = SourceCandidate(
        vendor="eastmoney",
        region="cn",
        fetcher=lambda: _query_eastmoney_us(ticker, s, e),
    )
    tencent_cand = SourceCandidate(
        vendor="tencent",
        region="cn",
        fetcher=lambda: _query_tencent_us(ticker, s, e),
    )

    if _is_foreign_ticker(ticker):
        dataset = "global_daily"
        candidates = [yahoo_cand, stooq_cand]
    elif use_yfinance:
        dataset = "us_daily"
        candidates = [yahoo_cand, stooq_cand, sina_cand, em_cand, tencent_cand]
    else:
        dataset = "us_daily"
        candidates = [sina_cand, em_cand, tencent_cand, yahoo_cand, stooq_cand]

    res = get_router().fetch(dataset, candidates)
    return format_csv_output(res.df, file_path, source_label=res.format_label())
