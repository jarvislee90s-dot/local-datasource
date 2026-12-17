"""provider 共享工具:日期过滤、上游列守卫、分钟深度守卫、新浪分钟通用路径。

分钟深度守卫是本仓库的明确设计决策(spec 2026-08-28 第三节):
请求区间早于数据源实际覆盖时报错并给补数指引,绝不静默返回残缺数据;
覆盖深度按返回数据的实际最早时间戳动态判定,不写死天数。
"""
from __future__ import annotations

from datetime import datetime

import akshare as ak
import pandas as pd
import yfinance as yf

from local_datasource.config import load_config


class EmptySourceError(ValueError):
    """单标空表：触发切源，但不冷却厂商。"""


class UpstreamRateLimitError(ValueError):
    """上游限流或网络硬故障（如被 yfinance 内部吞掉并写入 shared._ERRORS 的 429/超时）：触发切源并冷却厂商。"""


_YF_RATE_LIMIT_KEYWORDS: tuple[str, ...] = (
    "ratelimit",
    "rate limit",
    "too many",
    "429",
    "403",
    "timeout",
    "timed out",
    "connection",
    "proxy",
    "ssl",
    "502",
    "503",
    "504",
)


def clear_yf_shared_errors(ticker: str) -> None:
    """清理 yfinance.shared._ERRORS 中当前 ticker 的残留错误条目。"""
    try:
        from yfinance import shared
    except ImportError:
        return
    errors = getattr(shared, "_ERRORS", None)
    if isinstance(errors, dict):
        errors.pop(ticker, None)
        errors.pop(ticker.upper(), None)


def _is_yf_rate_limit_error(err_str: str | None) -> bool:
    if not err_str:
        return False
    lower = err_str.lower()
    return any(kw in lower for kw in _YF_RATE_LIMIT_KEYWORDS)


def download_yahoo_with_errors(ticker: str, **kwargs) -> tuple[pd.DataFrame | None, str | None]:
    """调用 yfinance 下载单标的，同时捕获真实 SDK 的 ctx.errors 或单测 mock 的 shared._ERRORS。"""
    import yfinance.multi as ym

    if yf.download is ym.download:
        ctx = ym._DownloadCtx()
        df = ym._download_impl(ctx, ticker, **kwargs)
        raw_err = ctx.errors.get(ticker.upper()) or ctx.errors.get(ticker)
        err = str(raw_err) if raw_err else None
        return df, err

    clear_yf_shared_errors(ticker)
    df = yf.download(ticker, **kwargs)
    err: str | None = None
    try:
        from yfinance import shared
    except ImportError:
        shared = None
    errors = getattr(shared, "_ERRORS", None) if shared is not None else None
    if isinstance(errors, dict):
        raw_err = errors.get(ticker) or errors.get(ticker.upper())
        if raw_err:
            err = str(raw_err)
    return df, err


def raise_if_yf_rate_limited(ticker: str) -> None:
    """检查 yfinance.shared._ERRORS，若命中限流或网络故障特征则抛 UpstreamRateLimitError。"""
    try:
        from yfinance import shared
    except ImportError:
        return
    errors = getattr(shared, "_ERRORS", None)
    if not isinstance(errors, dict):
        return
    err = errors.get(ticker) or errors.get(ticker.upper())
    if not err:
        return
    err_str = str(err)
    if _is_yf_rate_limit_error(err_str):
        raise UpstreamRateLimitError(
            f"Yahoo Finance({ticker})限流/网络故障: {err_str}。该源在当前网络不可达,请检查网络/代理后重试"
        )


class CoverageError(ValueError):
    """分钟深度不足:请求区间早于数据源实际覆盖。

    独立类型便于消费方(如 quant-chart)精确捕获并触发自己的补数流程;
    继承 ValueError,存量 ``except ValueError`` 行为不变。
    message 固定含覆盖区间(``YYYY-MM-DD``)与"补数"指引。
    """


def require_columns(
    df: pd.DataFrame, expected_columns: list[str], subject: str,
    hint: str = "请检查 akshare 版本",
) -> None:
    """上游列漂移守卫:缺列时报可读错误(缺失列 + 数据源 + 版本指引)。"""
    missing = [c for c in expected_columns if c not in df.columns]
    if missing:
        raise ValueError(f"{subject} 列名不受支持(缺 {missing}),{hint}")


def filter_by_date(
    df: pd.DataFrame,
    start_date: str | None = None,
    end_date: str | None = None,
    date_col: str = "date",
) -> pd.DataFrame:
    """把日期列统一为 ``YYYY-MM-DD`` 字符串后按闭区间过滤;边界为 None 表示该侧不设限。"""
    if df.empty or date_col not in df.columns:
        return df.iloc[0:0]
    df = df.copy()
    df[date_col] = pd.to_datetime(df[date_col]).dt.strftime("%Y-%m-%d")
    start = start_date or "0001-01-01"
    end = end_date or "9999-12-31"
    return df[(df[date_col] >= start) & (df[date_col] <= end)]


def filter_by_datetime(
    df: pd.DataFrame,
    start_date: str | None = None,
    end_date: str | None = None,
    dt_col: str = "datetime",
) -> pd.DataFrame:
    """把 datetime 列(``YYYY-MM-DD HH:MM:SS``)取日期部分后按闭区间过滤;None 表示不设限。"""
    if df.empty or dt_col not in df.columns:
        return df.iloc[0:0]
    df = df.copy()
    day = pd.to_datetime(df[dt_col]).dt.strftime("%Y-%m-%d")
    start = start_date or "0001-01-01"
    end = end_date or "9999-12-31"
    return df[(day >= start) & (day <= end)]


def validate_period(period: str) -> None:
    """统一校验 period 枚举,非法值报错而非静默按 daily。"""
    if period not in ("daily", "min"):
        raise ValueError(f"Unsupported period: {period}, use 'daily' or 'min'")


def check_kind_params(kind: str, *specs: tuple[str, object, str]) -> None:
    """kind 专属参数守卫:specs 形如 ``(参数名, 值, 允许的 kind)``。

    专属参数传到其他 kind 时显式报错(不静默忽略),报错文案在
    fx/spot/global_rates 三个聚合工具间保持统一。
    """
    for name, value, allowed in specs:
        if value is not None and kind != allowed:
            raise ValueError(f"{name} 仅在 kind={allowed} 时有效, kind={kind} 不支持")


def require_minute_range(start_date: str | None, end_date: str | None) -> None:
    """分钟模式必须提供起止日期(深度有限,用于覆盖校验)。"""
    if not start_date or not end_date:
        raise ValueError("period=min 需提供 start_date 与 end_date(分钟深度有限,用于覆盖校验)")


# 上交所/深交所官方休市日历（2025-2026）
_CN_MARKET_HOLIDAYS: frozenset[str] = frozenset({
    # 2025 年
    "2025-01-01",
    "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31",
    "2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04",
    "2025-04-04",
    "2025-05-01", "2025-05-02", "2025-05-03", "2025-05-04", "2025-05-05",
    "2025-06-02",
    "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-04",
    "2025-10-05", "2025-10-06", "2025-10-07", "2025-10-08",
    # 2026 年（上交所 2025-12-22 公告）
    "2026-01-01", "2026-01-02",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19",
    "2026-02-20", "2026-02-21", "2026-02-22", "2026-02-23",
    "2026-04-06",
    "2026-05-01", "2026-05-02", "2026-05-03", "2026-05-04", "2026-05-05",
    "2026-06-19",
    "2026-09-25",
    "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04",
    "2026-10-05", "2026-10-06", "2026-10-07",
})


def is_cn_trading_day(day: str | pd.Timestamp) -> bool:
    """判断给定日期是否为 A 股交易日（非周末且不在官方休市日历内）。"""
    ts = pd.Timestamp(day)
    return ts.weekday() < 5 and ts.strftime("%Y-%m-%d") not in _CN_MARKET_HOLIDAYS


def guard_minute_depth(
    df: pd.DataFrame,
    start_date: str,
    dt_col: str = "datetime",
    source: str = "腾讯",
    end_date: str | None = None,
    freq: str = "1",
    suspended_days: set[str] | None = None,
) -> None:
    """分钟深度守卫:按官方交易日历逐交易日校验覆盖完整性与开/收盘时段。

    - 缺日检查:覆盖前导/中间/尾部所有期望交易日(排除周末、官方休市及调用方传入的 suspended_days 独立停牌证据)。
    - 逐日交易时段开/收盘检查:
      - 开盘首根:当日最早时间戳不得晚于 ``09:30 + freq_min``;
      - 收盘末根(当传入 end_date 且该日已收盘时):当日最晚时间戳不得早于 ``15:00 - freq_min``。
    - 空表不在此报错,由上层统一抛 No data。
    """
    if df.empty:
        return
    times = pd.to_datetime(df[dt_col])
    valid_times = times.dropna()
    if valid_times.empty:
        return
    day_series = times.dt.strftime("%Y-%m-%d")
    actual_days = set(day_series.dropna())
    earliest_ts = valid_times.min()
    latest_ts = valid_times.max()
    earliest_day = earliest_ts.strftime("%Y-%m-%d")
    latest_day = latest_ts.strftime("%Y-%m-%d")

    try:
        freq_min = int(str(freq).lstrip("m"))
    except (TypeError, ValueError):
        freq_min = 1
    if freq_min not in (1, 5, 15, 30, 60):
        freq_min = 1

    first_bar_deadline = (
        pd.Timestamp("2000-01-01 09:30:00") + pd.Timedelta(minutes=freq_min)
    ).strftime("%H:%M:%S")
    last_bar_floor = (
        pd.Timestamp("2000-01-01 15:00:00") - pd.Timedelta(minutes=freq_min)
    ).strftime("%H:%M:%S")

    start_str = start_date[:10]
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if end_date:
        effective_end = min(end_date[:10], today)
    else:
        effective_end = max(start_str, latest_day)

    if start_str > effective_end:
        return

    suspended = suspended_days or set()
    expected_days = [
        d.strftime("%Y-%m-%d")
        for d in pd.date_range(start_str, effective_end, freq="D")
        if is_cn_trading_day(d) and d.strftime("%Y-%m-%d") not in suspended
    ]

    # 1. 缺日检查（前导/中间/尾部全部覆盖）
    missing_days = [d for d in expected_days if d not in actual_days]
    if missing_days:
        raise CoverageError(
            f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}), "
            f"缺失交易日 {missing_days[:5]}, 请从 Wind/终端导出 Excel 提供补数"
        )

    # 2. 逐日交易时段开/收盘检查
    for d in expected_days:
        day_times = times[day_series == d]
        day_first = day_times.min()
        if day_first.strftime("%H:%M:%S") > first_bar_deadline:
            raise CoverageError(
                f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}), "
                f"{d} 起点 {day_first.strftime('%Y-%m-%d %H:%M:%S')} 晚于开盘首根允许时间 {first_bar_deadline}(疑似被截断), "
                f"请从 Wind/终端导出 Excel 提供补数"
            )
        if end_date and (d < today or (d == today and now.strftime("%H:%M:%S") >= "15:05:00")):
            day_last = day_times.max()
            if day_last.strftime("%H:%M:%S") < last_bar_floor:
                raise CoverageError(
                    f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}), "
                    f"{d} 尾盘仅至 {day_last.strftime('%Y-%m-%d %H:%M:%S')} 早于收盘阈值 {last_bar_floor}(疑似被截断), "
                    f"请从 Wind/终端导出 Excel 提供补数"
                )


def to_compact_date(date_str: str | None, default_today: bool = True) -> str:
    """``YYYY-MM-DD`` → ``YYYYMMDD``;缺省取今天。"""
    if not date_str:
        if default_today:
            return datetime.now().strftime("%Y%m%d")
        raise ValueError("date required")
    return datetime.strptime(date_str, "%Y-%m-%d").strftime("%Y%m%d")


def fetch_tencent_minute(symbol: str, freq: str, start_date: str, end_date: str) -> pd.DataFrame:
    """新浪分钟通用路径(个股/指数/ETF 共用):拉取→列名归一→守卫→区间过滤。

    返回 DataFrame 含 ``datetime`` 列;过滤后为空时抛 ValueError。
    """
    df = ak.stock_zh_a_hist_min_sina(symbol=symbol, period=freq, adjust="")
    df = df.rename(columns={"day": "datetime"})
    guard_minute_depth(df, start_date, source="新浪", end_date=end_date, freq=freq)
    df = filter_by_datetime(df, start_date, end_date)
    if df.empty:
        raise ValueError(f"No minute data for {symbol} between {start_date} and {end_date}")
    return df


def fetch_yahoo_daily(
    ticker: str,
    start_date: str | None,
    end_date: str | None,
    columns: list[str],
    auto_adjust: bool = False,
) -> pd.DataFrame:
    """Yahoo Finance 日线通用路径(美元指数回退源/离岸与交叉盘共用)。

    yfinance 的 ``end`` 为排他区间,repo 契约是闭区间 → 补一天,再由
    ``filter_by_date`` 截齐;start/end 缺任一时取 ``period="max"``。
    Yahoo 异常,以及被拒/限流时 yfinance 不抛异常而返回空表的情形,
    统一报含"不可达"的网络指引并保留异常链。
    """
    kwargs: dict = {"progress": False, "auto_adjust": auto_adjust}
    timeout = float(load_config().routing.timeout_seconds)
    if timeout > 0:
        kwargs["timeout"] = timeout
    if start_date and end_date:
        kwargs["start"] = start_date
        kwargs["end"] = (pd.Timestamp(end_date) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        kwargs["period"] = "max"
    try:
        df, err = download_yahoo_with_errors(ticker, **kwargs)
    except Exception as e:  # noqa: BLE001 - Yahoo 限流/断网时异常类型不定,统一报网络指引
        raise ValueError(
            f"Yahoo Finance({ticker})请求失败: {e}。该源在当前网络不可达,请检查网络/代理后重试"
        ) from e
    if df is None or df.empty:
        if _is_yf_rate_limit_error(err):
            raise UpstreamRateLimitError(
                f"Yahoo Finance({ticker})限流/网络故障: {err}。该源在当前网络不可达,请检查网络/代理后重试"
            )
        raise EmptySourceError(
            f"Yahoo Finance({ticker})返回空数据。该源在当前网络不可达(或代码无数据),"
            f"请检查网络/代理后重试"
        )
    if isinstance(df.columns, pd.MultiIndex):  # 单标的下载也会带 ticker 层,取价格层
        df.columns = df.columns.get_level_values(0)
    df = df.reset_index()
    df.columns = [str(c).lower() for c in df.columns]
    require_columns(df, columns, f"yfinance {ticker}", hint="请检查 yfinance 版本")
    return df[columns]