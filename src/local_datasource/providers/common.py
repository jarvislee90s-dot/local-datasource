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
    lower = err_str.lower()
    if any(kw in lower for kw in _YF_RATE_LIMIT_KEYWORDS):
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


def guard_minute_depth(
    df: pd.DataFrame,
    start_date: str,
    dt_col: str = "datetime",
    source: str = "腾讯",
    end_date: str | None = None,
    freq: str = "1",
) -> None:
    """分钟深度守卫:校验原始分钟数据是否完整覆盖请求区间(前导缺日/同日起点截断/尾部缺段/已收盘尾日盘中截断)。

    - 前导缺日:[start_date, earliest_day) 含工作日(周一至周五)时报错;纯周末放行。
    - 同日起点截断:按交易时段与粒度计算首日开盘首根最晚允许时间 ``09:30 + freq_min``
      (1m->09:31, 5m->09:35, 15m->09:45, 30m->10:00, 60m->10:30);
      earliest_day == start_date 且最早时间戳晚于该阈值时报错
      (若首日盘中停牌复牌,原始数据含前日记录 earliest_day < start_date,不会误报)。
    - 尾部缺段与已收盘尾日截断:若传 end_date,取 effective_end = min(end_date, today);
      1) latest_day < effective_end 且 (latest_day, effective_end] 含工作日时报错;
      2) 若 effective_end 已收盘(effective_end < today 或当前 >= 15:05:00),
         且 latest_day == effective_end 且最晚时间戳早于 ``15:00 - freq_min``
         (1m->14:59, 5m->14:55, 15m->14:45, 30m->14:30, 60m->14:00)时报错
         (若盘中实时查询或原始数据含后续交易日记录 latest_day > effective_end,不误报)。
    - 空表不在此报错,由上层统一抛 No data。
    """
    if df.empty:
        return
    times = pd.to_datetime(df[dt_col])
    earliest_ts = times.min()
    latest_ts = times.max()
    if pd.isna(earliest_ts) or pd.isna(latest_ts):
        return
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

    # 检查 1: 前导缺日
    if start_date[:10] < earliest_day:
        start_dt = pd.Timestamp(start_date[:10])
        earliest_dt = pd.Timestamp(earliest_day)
        gap_days = pd.date_range(start_dt, earliest_dt - pd.Timedelta(days=1), freq="D")
        if any(d.weekday() < 5 for d in gap_days):
            raise CoverageError(
                f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}),"
                f"更早区间请从 Wind/终端导出 Excel 提供补数"
            )

    # 检查 2: 同日起点截断
    if earliest_day == start_date[:10] and earliest_ts.strftime("%H:%M:%S") > first_bar_deadline:
        raise CoverageError(
            f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}),"
            f"起点 {earliest_ts.strftime('%Y-%m-%d %H:%M:%S')} 晚于开盘首根允许时间 {first_bar_deadline}(疑似被截断),"
            f"请从 Wind/终端导出 Excel 提供补数"
        )

    # 检查 3: 尾部缺段 + 已收盘尾日盘中截断
    if end_date:
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        effective_end = min(end_date[:10], today)
        if latest_day < effective_end:
            tail_days = pd.date_range(
                pd.Timestamp(latest_day) + pd.Timedelta(days=1),
                pd.Timestamp(effective_end),
                freq="D",
            )
            if any(d.weekday() < 5 for d in tail_days):
                raise CoverageError(
                    f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}),"
                    f"尾部缺失至 {effective_end},请从 Wind/终端导出 Excel 提供补数"
                )
        else:
            is_closed = (effective_end < today) or (
                effective_end == today and now.strftime("%H:%M:%S") >= "15:05:00"
            )
            if (
                is_closed
                and latest_day == effective_end
                and latest_ts.strftime("%H:%M:%S") < last_bar_floor
            ):
                raise CoverageError(
                    f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}),"
                    f"尾日仅至 {latest_ts.strftime('%Y-%m-%d %H:%M:%S')} 早于收盘阈值 {last_bar_floor}(疑似被截断),"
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
    clear_yf_shared_errors(ticker)
    try:
        df = yf.download(ticker, **kwargs)
    except Exception as e:  # noqa: BLE001 - Yahoo 限流/断网时异常类型不定,统一报网络指引
        raise ValueError(
            f"Yahoo Finance({ticker})请求失败: {e}。该源在当前网络不可达,请检查网络/代理后重试"
        ) from e
    if df is None or df.empty:
        raise_if_yf_rate_limited(ticker)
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