"""provider 共享工具:日期过滤、上游列守卫、分钟深度守卫、新浪分钟通用路径。

分钟深度守卫是本仓库的明确设计决策(spec 2026-08-28 第三节):
请求区间早于数据源实际覆盖时报错并给补数指引,绝不静默返回残缺数据;
覆盖深度按返回数据的实际最早时间戳动态判定,不写死天数。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Callable, Literal

import akshare as ak
import numpy as np
import pandas as pd
import yfinance as yf

from local_datasource.config import load_config
from local_datasource.providers.ak_compat import call_ak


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
    return any(kw in lower for kw in _YF_RATE_LIMIT_KEYWORDS) or "yfratelimiterror" in lower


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

    def __init__(
        self,
        message: str,
        *,
        partial_df: pd.DataFrame | None = None,
        coverage_range: str | None = None,
        warning: str | None = None,
        soft_partial: bool = False,
    ) -> None:
        super().__init__(message)
        self.partial_df = partial_df
        self.coverage_range = coverage_range
        self.warning = warning
        self.soft_partial = soft_partial


class SchemaDriftError(ValueError):
    """上游返回列漂移、缺少规范必需列或同时间槽价格冲突时抛出。"""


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


# 上交所/深交所官方休市日历（2025-2027）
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
    # 2027 年（上交所/深交所公告）
    "2027-01-01", "2027-01-02", "2027-01-03",
    "2027-02-05", "2027-02-06", "2027-02-07", "2027-02-08", "2027-02-09",
    "2027-02-10", "2027-02-11", "2027-02-12", "2027-02-13", "2027-02-14",
    "2027-04-03", "2027-04-04", "2027-04-05",
    "2027-05-01", "2027-05-02", "2027-05-03", "2027-05-04", "2027-05-05",
    "2027-06-09",
    "2027-09-15",
    "2027-10-01", "2027-10-02", "2027-10-03", "2027-10-04",
    "2027-10-05", "2027-10-06", "2027-10-07",
})


try:
    from zoneinfo import ZoneInfo

    _CN_TZ: tzinfo = ZoneInfo("Asia/Shanghai")
except Exception:  # pragma: no cover - Windows 无 tzdata 时回落 UTC+8
    _CN_TZ = timezone(timedelta(hours=8))

_CN_VERIFIED_YEARS: frozenset[int] = frozenset({2025, 2026, 2027})


def unverified_cn_years(start_date: str, end_date: str) -> list[int]:
    """返回区间内未收录进官方休市日历的年份列表。"""
    s_year = int(start_date[:4])
    e_year = int(end_date[:4])
    return [y for y in range(s_year, e_year + 1) if y not in _CN_VERIFIED_YEARS]


def cn_now() -> datetime:
    """返回带 Asia/Shanghai（或 UTC+8 回落）时区的当前北京时间。"""
    return datetime.now(_CN_TZ)


def is_cn_trading_day(day: str | pd.Timestamp) -> bool:
    """判断给定日期是否为 A 股交易日（非周末且不在官方休市日历内）。"""
    ts = pd.Timestamp(day)
    return ts.weekday() < 5 and ts.strftime("%Y-%m-%d") not in _CN_MARKET_HOLIDAYS


@dataclass(frozen=True)
class CnDailyExpectedPlan:
    """A 股日线有效区间与应有已收盘交易日计划（单次请求内跨源复用）。"""

    effective_start: str
    closed_end: str
    expected_days: tuple[str, ...]
    listing_date: str | None = None
    verified_trading_days: frozenset[str] = frozenset()
    excluded_full_day_halts: frozenset[str] = frozenset()
    today_sh: str = ""
    is_today_post_close: bool = False


def _append_coverage_warning(df: pd.DataFrame, msg: str) -> None:
    prev = df.attrs.get("coverage_warning")
    if prev and str(prev).strip():
        if msg not in str(prev):
            df.attrs["coverage_warning"] = f"{prev}; {msg}"
    else:
        df.attrs["coverage_warning"] = msg


def build_cn_daily_expected_plan(
    start_date: str | None,
    end_date: str | None,
    *,
    listing_date: str | None = None,
    suspended_days: set[str] | frozenset[str] | None = None,
    verified_trading_days: set[str] | frozenset[str] | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> CnDailyExpectedPlan:
    """计算 A 股日线在 [start_date, end_date] 内的有效区间与应有已收盘交易日列表。"""
    raw_now = (now_fn or cn_now)()
    now_sh = raw_now.replace(tzinfo=_CN_TZ) if raw_now.tzinfo is None else raw_now.astimezone(_CN_TZ)
    today_sh = now_sh.strftime("%Y-%m-%d")
    now_hms = now_sh.strftime("%H:%M:%S")
    is_today_closed = now_hms >= "15:05:00"
    is_today_trading = (
        is_cn_trading_day(now_sh) if now_sh.year in _CN_VERIFIED_YEARS else now_sh.weekday() < 5
    )
    yesterday_sh = (now_sh - timedelta(days=1)).strftime("%Y-%m-%d")

    norm_listing = listing_date[:10] if listing_date else None
    excluded_halts = frozenset(
        str(d).strip()[:10] for d in (suspended_days or ()) if str(d).strip()
    )
    norm_verified = frozenset(
        str(d).strip()[:10] for d in (verified_trading_days or ()) if str(d).strip()
    )
    if not start_date or not end_date:
        return CnDailyExpectedPlan(
            effective_start=norm_listing or (start_date[:10] if start_date else ""),
            closed_end=min(end_date[:10], today_sh if is_today_closed else yesterday_sh) if end_date else "",
            expected_days=(),
            listing_date=norm_listing,
            verified_trading_days=norm_verified,
            excluded_full_day_halts=excluded_halts,
            today_sh=today_sh,
            is_today_post_close=False,
        )

    effective_start = max(start_date[:10], norm_listing) if norm_listing else start_date[:10]
    closed_end = min(end_date[:10], today_sh if is_today_closed else yesterday_sh)
    is_today_post_close = bool(
        is_today_trading and is_today_closed and end_date[:10] >= today_sh
    )
    if effective_start > closed_end:
        expected_days: tuple[str, ...] = ()
    else:
        expected_days = tuple(
            d_str
            for d in pd.date_range(effective_start, closed_end, freq="D")
            if d.year in _CN_VERIFIED_YEARS
            and is_cn_trading_day(d)
            and (d_str := d.strftime("%Y-%m-%d")) not in excluded_halts
        )

    return CnDailyExpectedPlan(
        effective_start=effective_start,
        closed_end=closed_end,
        expected_days=expected_days,
        listing_date=norm_listing,
        verified_trading_days=norm_verified,
        excluded_full_day_halts=excluded_halts,
        today_sh=today_sh,
        is_today_post_close=is_today_post_close,
    )


def guard_cn_daily_coverage(
    df: pd.DataFrame,
    start_date: str | None,
    end_date: str | None,
    *,
    date_col: str = "date",
    source: str = "tencent",
    listing_date: str | None = None,
    suspended_days: set[str] | frozenset[str] | None = None,
    verified_trading_days: set[str] | frozenset[str] | None = None,
    expected_plan: CnDailyExpectedPlan | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> pd.DataFrame:
    """A 股日线已核实交易日覆盖守卫：裁掉上市前脏行与可信全日停牌脏行，并仅对已核实年份（2025-2026）校验已收盘交易日是否完整。"""
    if df is None or df.empty or not start_date or not end_date:
        return df

    plan = expected_plan or build_cn_daily_expected_plan(
        start_date,
        end_date,
        listing_date=listing_date,
        suspended_days=suspended_days,
        verified_trading_days=verified_trading_days,
        now_fn=now_fn,
    )

    out = df.copy()
    parsed_dates = pd.to_datetime(out[date_col], errors="coerce").dt.strftime("%Y-%m-%d")
    if plan.listing_date:
        out = out[parsed_dates >= plan.listing_date].reset_index(drop=True)
        parsed_dates = pd.to_datetime(out[date_col], errors="coerce").dt.strftime("%Y-%m-%d")

    if plan.excluded_full_day_halts and not out.empty:
        out = out[~parsed_dates.isin(plan.excluded_full_day_halts)].reset_index(drop=True)

    if out.empty and not plan.expected_days:
        raise EmptySourceError(f"日线数据(源: {source})剔除上市前/全日停牌行后无有效行情")

    if not out.empty:
        raw_dates = pd.to_datetime(out[date_col], errors="coerce")
        if raw_dates.isna().any():
            raise SchemaDriftError(f"日线数据(源: {source})存在无法解析的日期")
        out[date_col] = raw_dates.dt.strftime("%Y-%m-%d")

        missing_cols = [c for c in _REQUIRED_OHLCV_COLS if c not in out.columns]
        if missing_cols:
            raise SchemaDriftError(f"日线数据(源: {source})缺少必需列 {missing_cols}")

        bad_cols: list[str] = []
        numeric_cols: dict[str, pd.Series] = {}
        for c in _REQUIRED_OHLCV_COLS:
            num = pd.to_numeric(out[c], errors="coerce")
            if num.isna().any() or not np.isfinite(num.to_numpy(dtype=float)).all():
                bad_cols.append(c)
            else:
                numeric_cols[c] = num
        if bad_cols:
            raise SchemaDriftError(f"日线数据(源: {source})存在无效或非有限 OHLCV 数值(列: {bad_cols})")
        for c, num in numeric_cols.items():
            out[c] = num

        other_cols = [c for c in out.columns if c not in (date_col, *_REQUIRED_OHLCV_COLS)]
        val_cols = [*_REQUIRED_OHLCV_COLS, *other_cols]
        dedup_df = pd.DataFrame({date_col: out[date_col]}, index=out.index)
        for c in val_cols:
            if c in _REQUIRED_OHLCV_COLS:
                dedup_df[c] = out[c]
            else:
                num = pd.to_numeric(out[c], errors="coerce")
                dedup_df[c] = num.where(num.notna() | out[c].isna(), out[c].astype(str))
        keep_idx = dedup_df.drop_duplicates(subset=[date_col, *val_cols], keep="first").index
        out = out.loc[keep_idx].copy()

        dup_mask = out.duplicated(subset=[date_col], keep=False)
        if dup_mask.any():
            conflict_dates = sorted(out.loc[dup_mask, date_col].unique().tolist())
            raise SchemaDriftError(f"日线数据(源: {source})存在同日行情冲突({conflict_dates[:3]})")

        out = out.sort_values(date_col).reset_index(drop=True)

    if not plan.expected_days:
        return out

    actual_days = set(out[date_col])
    missing = [d for d in plan.expected_days if d not in actual_days]
    if missing:
        cov_range = (
            f"{out[date_col].min()} ~ {out[date_col].max()}" if not out.empty else None
        )
        pending_today = [
            d
            for d in missing
            if plan.is_today_post_close
            and d == plan.today_sh
            and d not in plan.verified_trading_days
        ]
        hard_missing = [d for d in missing if d not in pending_today]
        if not hard_missing and pending_today:
            if not out.empty:
                msg = f"latest trading day ({plan.today_sh}) not yet published by upstream"
                raise CoverageError(
                    f"日线数据(源: {source})缺少今日({plan.today_sh})已收盘数据，"
                    f"上游可能尚未更新，请稍后重试或从 Wind/终端导出 Excel 提供补数",
                    partial_df=out,
                    coverage_range=cov_range,
                    warning=msg,
                    soft_partial=True,
                )
            raise CoverageError(
                f"日线数据(源: {source})缺少今日({plan.today_sh})已收盘数据，"
                f"上游可能尚未更新，请稍后重试或从 Wind/终端导出 Excel 提供补数",
                partial_df=None,
                coverage_range=None,
                soft_partial=False,
            )

        confirmed_missing = [d for d in hard_missing if d in plan.verified_trading_days]
        first_missing = hard_missing[0] if hard_missing else missing[0]
        if confirmed_missing and len(confirmed_missing) == len(hard_missing):
            raise CoverageError(
                f"日线数据(源: {source})已确认应有交易但缺失 {len(hard_missing)} 个已收盘交易日"
                f"(首个缺失: {first_missing}), 请从 Wind/终端导出 Excel 提供补数",
                partial_df=out if not out.empty else None,
                coverage_range=cov_range,
            )
        raise CoverageError(
            f"日线数据(源: {source})缺失 {len(hard_missing)} 个已收盘交易日且个券交易状态未核实"
            f"(首个缺失: {first_missing}), 请补充可信证券状态元数据或从 Wind/终端导出 Excel 提供补数",
            partial_df=out if not out.empty else None,
            coverage_range=cov_range,
        )
    return out


def guard_minute_depth(
    df: pd.DataFrame,
    start_date: str,
    dt_col: str = "datetime",
    source: str = "腾讯",
    *,
    end_date: str | None = None,
) -> None:
    """分钟深度守卫（期货 / Yahoo 专用）: 校验返回数据最早时间戳是否覆盖请求起点。

    - 若 start_date 到 earliest_day 之间全部为周末（周六/周日），不误报 CoverageError。
    - 绝不把 A 股 09:30-11:30 / 13:00-15:00 时段规则套给期货夜盘或美股 Yahoo。
    - 深度按上游原始起点判断；供路由器降级的部分结果只保留请求区间内的行。
    - 空表不在此报错,由上层统一抛 No data。
    """
    if df.empty:
        return
    times = pd.to_datetime(df[dt_col]).dropna()
    if times.empty:
        return
    earliest_ts = times.min()
    latest_ts = times.max()
    earliest_day = earliest_ts.strftime("%Y-%m-%d")
    latest_day = latest_ts.strftime("%Y-%m-%d")
    start_str = start_date[:10]
    if start_str < earliest_day:
        gap_days = pd.date_range(start_str, earliest_day, freq="D")[:-1]
        if any(d.weekday() < 5 for d in gap_days):
            partial = filter_by_datetime(df, start_date, end_date, dt_col=dt_col)
            if partial.empty:
                raise CoverageError(
                    f"分钟请求区间 {start_str} 至 {end_date or latest_day} 与数据源实际覆盖 "
                    f"{earliest_day} 至 {latest_day}(源: {source})无交集，请从 Wind/终端导出 Excel 提供补数"
                )
            usable_end = pd.to_datetime(partial[dt_col]).max().strftime("%Y-%m-%d")
            raise CoverageError(
                f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}), "
                f"请求起点 {start_str} 早于实际覆盖, 请从 Wind/终端导出 Excel 提供补数",
                partial_df=partial,
                coverage_range=f"{earliest_day} ~ {usable_end}",
            )


def _parse_freq_minutes(freq: str | int) -> int:
    s = str(freq).strip().lower()
    if s.endswith("min"):
        s = s[:-3]
    elif s.endswith("m"):
        s = s[:-1]
    elif s.startswith("m"):
        s = s[1:]
    try:
        val = int(s)
    except ValueError as e:
        raise ValueError(f"Unsupported minute freq: {freq}") from e
    if val not in (1, 5, 15, 30, 60):
        raise ValueError(f"Unsupported minute freq: {freq}")
    return val


def expected_cn_minute_slots(
    start_date: str,
    end_date: str,
    freq: str = "1",
    *,
    bar_stamp: Literal["end", "start"] = "end",
    now_fn: Callable[[], datetime] | None = None,
    suspended_days: set[str] | None = None,
    suspended_slots: set[str] | None = None,
) -> list[str]:
    """生成 A 股在 [start_date, end_date] 区间内应有的交易时间槽列表（YYYY-MM-DD HH:MM:SS）。"""
    if bar_stamp not in ("end", "start"):
        raise ValueError(f"Unsupported bar_stamp: {bar_stamp}")
    freq_min = _parse_freq_minutes(freq)

    raw_now = now_fn() if now_fn is not None else cn_now()
    now_sh = raw_now.replace(tzinfo=_CN_TZ) if raw_now.tzinfo is None else raw_now.astimezone(_CN_TZ)
    today_sh = now_sh.strftime("%Y-%m-%d")
    now_hms = now_sh.strftime("%H:%M:%S")

    start_str = start_date[:10]
    effective_end = min(end_date[:10], today_sh)
    if start_str > effective_end:
        return []

    susp_days = suspended_days or set()
    susp_slots = suspended_slots or set()

    n_am = 120 // freq_min
    n_pm = 120 // freq_min
    am_base = pd.Timestamp("2000-01-01 09:30:00")
    pm_base = pd.Timestamp("2000-01-01 13:00:00")

    # 预先构造单日 (stamp_hms, end_hms) 模板：上午与下午分别独立生成，绝不跨午休
    day_template: list[tuple[str, str]] = []
    if bar_stamp == "end":
        for k in range(1, n_am + 1):
            t = (am_base + pd.Timedelta(minutes=k * freq_min)).strftime("%H:%M:%S")
            day_template.append((t, t))
        for k in range(1, n_pm + 1):
            t = (pm_base + pd.Timedelta(minutes=k * freq_min)).strftime("%H:%M:%S")
            day_template.append((t, t))
    else:
        for k in range(n_am):
            ts_start = am_base + pd.Timedelta(minutes=k * freq_min)
            ts_end = ts_start + pd.Timedelta(minutes=freq_min)
            day_template.append((ts_start.strftime("%H:%M:%S"), ts_end.strftime("%H:%M:%S")))
        for k in range(n_pm):
            ts_start = pm_base + pd.Timedelta(minutes=k * freq_min)
            ts_end = ts_start + pd.Timedelta(minutes=freq_min)
            day_template.append((ts_start.strftime("%H:%M:%S"), ts_end.strftime("%H:%M:%S")))

    expected: list[str] = []
    for d in pd.date_range(start_str, effective_end, freq="D"):
        d_str = d.strftime("%Y-%m-%d")
        is_trading = is_cn_trading_day(d) if d.year in _CN_VERIFIED_YEARS else d.weekday() < 5
        if not is_trading or d_str in susp_days:
            continue
        is_today = d_str == today_sh
        for stamp_hms, end_hms in day_template:
            if is_today and end_hms > now_hms:
                continue
            slot = f"{d_str} {stamp_hms}"
            if slot in susp_slots:
                continue
            expected.append(slot)
    return expected


_REQUIRED_OHLCV_COLS: tuple[str, ...] = ("open", "high", "low", "close", "volume")


def guard_cn_minute_slots(
    df: pd.DataFrame | None,
    start_date: str,
    end_date: str,
    freq: str = "1",
    *,
    dt_col: str = "datetime",
    source: str = "新浪",
    bar_stamp: Literal["end", "start"] = "end",
    now_fn: Callable[[], datetime] | None = None,
    suspended_days: set[str] | None = None,
    suspended_slots: set[str] | None = None,
) -> pd.DataFrame:
    """A 股分钟时间槽守卫：清洗、去重、冲突拒绝并按应有交易时间槽集合精确校验覆盖完整性。

    返回经过校验与清洗的 DataFrame（调用方必须仅使用该返回值落盘）：
    - 空表直接返回空表，交由上层抛 No data。
    - 仅保留请求范围内已完成的合法时间槽，剔除未来/午休/范围外 bar。
    - 完全相同的重复行去重保留 1 根；同时间槽 OHLCV 冲突立即抛 SchemaDriftError。
    - 缺失应有交易时间槽抛 CoverageError。
    """
    if df is None or df.empty:
        return df if df is not None else pd.DataFrame()

    expected = expected_cn_minute_slots(
        start_date,
        end_date,
        freq=freq,
        bar_stamp=bar_stamp,
        now_fn=now_fn,
        suspended_days=suspended_days,
        suspended_slots=suspended_slots,
    )
    raw_now = now_fn() if now_fn is not None else cn_now()
    now_sh = raw_now.replace(tzinfo=_CN_TZ) if raw_now.tzinfo is None else raw_now.astimezone(_CN_TZ)
    eff_end = min(end_date[:10], now_sh.strftime("%Y-%m-%d"))
    unverified_yrs = unverified_cn_years(start_date[:10], eff_end) if start_date[:10] <= eff_end else []
    unverified_warn = (
        f"unverified holiday calendar for year(s) {unverified_yrs}" if unverified_yrs else None
    )

    out = df.copy()
    raw_times = pd.to_datetime(out[dt_col], errors="coerce")
    valid_mask = raw_times.notna()
    out = out.loc[valid_mask].copy()
    times = raw_times.loc[valid_mask]
    out[dt_col] = times.dt.strftime("%Y-%m-%d %H:%M:%S")

    if not expected:
        return out.iloc[0:0]

    expected_set = set(expected)
    out = out[out[dt_col].isin(expected_set)].copy()

    missing_cols = [c for c in _REQUIRED_OHLCV_COLS if c not in out.columns]
    if missing_cols:
        raise SchemaDriftError(f"{source} 分钟数据缺少必需列 {missing_cols}")

    if not out.empty:
        bad_cols: list[str] = []
        numeric_cols: dict[str, pd.Series] = {}
        for c in _REQUIRED_OHLCV_COLS:
            num = pd.to_numeric(out[c], errors="coerce")
            if num.isna().any() or not np.isfinite(num.to_numpy(dtype=float)).all():
                bad_cols.append(c)
            else:
                numeric_cols[c] = num
        if bad_cols:
            raise SchemaDriftError(f"{source} 分钟数据存在无效或非有限 OHLCV 数值(列: {bad_cols})")
        for c, num in numeric_cols.items():
            out[c] = num

    val_cols = [c for c in (*_REQUIRED_OHLCV_COLS, "amount") if c in out.columns]
    if val_cols and not out.empty:
        dedup_df = pd.DataFrame({dt_col: out[dt_col]}, index=out.index)
        for c in val_cols:
            if c in _REQUIRED_OHLCV_COLS:
                dedup_df[c] = out[c]
            else:
                num = pd.to_numeric(out[c], errors="coerce")
                dedup_df[c] = num.where(num.notna() | out[c].isna(), out[c].astype(str))
        keep_idx = dedup_df.drop_duplicates(subset=[dt_col, *val_cols], keep="first").index
        out = out.loc[keep_idx].copy()
    else:
        out = out.drop_duplicates(subset=[dt_col], keep="first").copy()

    dup_mask = out.duplicated(subset=[dt_col], keep=False)
    if dup_mask.any():
        conflict_slots = sorted(out.loc[dup_mask, dt_col].unique().tolist())
        raise SchemaDriftError(f"{source} 分钟数据存在同时间槽价格冲突({conflict_slots[:3]})")

    verified_expected = [s for s in expected if int(s[:4]) in _CN_VERIFIED_YEARS]
    actual = set(out[dt_col])
    missing = [s for s in verified_expected if s not in actual]
    if out.empty and not verified_expected:
        return out.iloc[0:0]
    if missing:
        if not out.empty:
            earliest_day = out[dt_col].min()[:10]
            latest_day = out[dt_col].max()[:10]
        elif not times.empty:
            earliest_day = times.min().strftime("%Y-%m-%d")
            latest_day = times.max().strftime("%Y-%m-%d")
        else:
            earliest_day = "N/A"
            latest_day = "N/A"
        raise CoverageError(
            f"分钟数据仅覆盖 {earliest_day} 至 {latest_day}(源: {source}), "
            f"缺失 {len(missing)} 个交易时间槽(首个缺失: {missing[0]}), "
            f"请从 Wind/终端导出 Excel 提供补数",
            partial_df=out.sort_values(dt_col).reset_index(drop=True) if not out.empty else None,
            coverage_range=f"{earliest_day} ~ {latest_day}",
            warning=unverified_warn,
        )

    result = out.sort_values(dt_col).reset_index(drop=True)
    if unverified_warn:
        _append_coverage_warning(result, unverified_warn)
    return result


def to_compact_date(date_str: str | None, default_today: bool = True) -> str:
    """``YYYY-MM-DD`` → ``YYYYMMDD``;缺省取今天。"""
    if not date_str:
        if default_today:
            return datetime.now().strftime("%Y%m%d")
        raise ValueError("date required")
    return datetime.strptime(date_str, "%Y-%m-%d").strftime("%Y%m%d")


def fetch_tencent_minute(
    symbol: str,
    freq: str,
    start_date: str,
    end_date: str,
    *,
    now_fn: Callable[[], datetime] | None = None,
    suspended_days: set[str] | None = None,
) -> pd.DataFrame:
    """新浪分钟通用路径(个股/指数/ETF 共用):拉取→列名归一→守卫清洗。

    返回经过校验与清洗的 DataFrame 含 ``datetime`` 列;为空时抛 ValueError。
    """
    df = call_ak(
        ak,
        "stock_zh_a_hist_min_sina",
        "stock_zh_a_minute",
        serialize=True,
        symbol=symbol,
        period=freq,
        adjust="",
    )
    df = df.rename(columns={"day": "datetime"})
    df = guard_cn_minute_slots(
        df,
        start_date,
        end_date,
        freq=freq,
        dt_col="datetime",
        source="新浪",
        bar_stamp="end",
        now_fn=now_fn,
        suspended_days=suspended_days,
    )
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
        err_msg = str(e)
        if _is_yf_rate_limit_error(err_msg) or _is_yf_rate_limit_error(type(e).__name__):
            raise UpstreamRateLimitError(
                f"Yahoo Finance({ticker})限流/网络故障: {err_msg}。该源在当前网络不可达,请检查网络/代理后重试"
            ) from e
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