"""A股场内 ETF provider:日线(5 源路由)+ 分钟(3 源路由 + 高频前置护栏)。

新浪 ETF 日线源无复权参数,返回原始价格(已在 SKILL.md 注意中明示)。
"""
from __future__ import annotations

from datetime import datetime, timedelta
import re
from typing import Literal

import akshare as ak
import pandas as pd

from local_datasource.formatters import format_csv_output
from local_datasource.providers.ak_compat import call_ak
from local_datasource.providers.common import (
    fetch_tencent_minute,
    fetch_yahoo_daily,
    filter_by_date,
    guard_cn_minute_slots,
    require_minute_range,
    to_compact_date,
    validate_period,
)
from local_datasource.providers.router import BusinessInputError, SourceCandidate, get_router
from local_datasource.providers.schema import (
    guard_preflight_minute_span,
    map_direct,
    map_transform,
    scale_turnover_pct_to_ratio,
    scale_volume_lots_to_shares,
    to_stooq_symbol,
    to_yahoo_symbol,
)
from local_datasource.providers.sources import (
    fetch_stooq_daily,
    fetch_tencent_http_daily,
    fetch_tencent_http_min,
)


EtfPeriod = Literal["daily", "min"]
EtfKind = Literal["hist", "nav", "scale", "premium"]
_SSE_SCALE_MAX_DAYS = 60
_SZSE_SCALE_CHUNK_DAYS = 180

_EM_CN_COLS: dict[str, str] = {
    "日期": "date",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
    "涨跌幅": "pct_chg",
    "换手率": "turnover",
}

_EM_MIN_COLS: dict[str, str] = {
    "时间": "datetime",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
}


def _normalize_etf_code(symbol: str) -> str:
    """ETF 代码归一为 ``sh/sz + 6 位``:``5`` 开头沪市,``15x/16x`` 深市。

    带前缀输入剥前缀后走同一套数字段校验(数字段为准,前缀冲突自动纠正);
    非 ETF 数字段(股票/转债)立即拒绝。
    """
    s = re.sub(r"\.(sh|sz)$", "", str(symbol).strip(), flags=re.IGNORECASE).lower()
    m = re.fullmatch(r"(sh|sz)(\d{6})", s)
    digits = m.group(2) if m else s
    if re.fullmatch(r"\d{6}", digits):
        if digits.startswith("5"):
            return f"sh{digits}"
        if digits.startswith(("15", "16")):
            return f"sz{digits}"
        raise ValueError(f"Not an ETF code (ETF: 5 开头沪市 / 15x·16x 深市): {symbol}")
    raise ValueError(f"Invalid ETF code: {symbol}(示例: 510300 / sh510300)")


def _etf_digits(code: str) -> str:
    return re.sub(r"^(sh|sz)", "", code, flags=re.IGNORECASE)


def _query_etf_min(
    code: str,
    freq: str,
    start_date: str | None,
    end_date: str | None,
    file_path: str,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[str, str]:
    require_minute_range(start_date, end_date)
    guard_preflight_minute_span(freq, start_date, end_date, source=source)
    assert start_date is not None and end_date is not None

    digits = _etf_digits(code)
    freq_str = str(freq).strip().lower().strip("m")

    def _fetch_em_min() -> pd.DataFrame:
        raw = ak.fund_etf_hist_min_em(
            symbol=digits,
            start_date=f"{start_date} 09:30:00",
            end_date=f"{end_date} 15:00:00",
            period=freq_str,
            adjust="",
        )
        if raw is not None and not raw.empty:
            raw = raw.rename(columns=_EM_MIN_COLS)
            if "datetime" in raw.columns:
                raw = guard_cn_minute_slots(
                    raw, start_date, end_date, freq=freq,
                    dt_col="datetime", source="东财", bar_stamp="end",
                )
        return map_transform(
            raw,
            "etf_min",
            transforms=[scale_volume_lots_to_shares],
            start_date=start_date,
            end_date=end_date,
        )

    def _fetch_tx_min() -> pd.DataFrame:
        raw = fetch_tencent_http_min(code, freq=freq_str, start_date=start_date, end_date=end_date)
        if raw is not None and not raw.empty and "datetime" in raw.columns:
            raw = guard_cn_minute_slots(
                raw, start_date, end_date, freq=freq,
                dt_col="datetime", source="腾讯", bar_stamp="end",
            )
        return map_transform(
            raw,
            "etf_min",
            transforms=[scale_volume_lots_to_shares],
            start_date=start_date,
            end_date=end_date,
        )

    candidates = [
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: fetch_tencent_minute(code, freq, start_date, end_date),
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=_fetch_em_min,
        ),
        SourceCandidate(
            vendor="tencent",
            region="cn",
            fetcher=_fetch_tx_min,
        ),
    ]
    res = get_router().fetch("etf_min", candidates, allow_partial=allow_partial, source=source)
    return format_csv_output(res.df, file_path, source_label=res.format_label(), warning=res.warning)


def _fetch_etf_daily_result(
    code: str,
    start_date: str | None,
    end_date: str | None,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
):
    digits = _etf_digits(code)
    start_fmt = to_compact_date(start_date) if start_date else "19700101"
    end_fmt = to_compact_date(end_date) if end_date else datetime.now().strftime("%Y%m%d")
    yahoo_sym = to_yahoo_symbol(code, "etf")
    stooq_sym = to_stooq_symbol(code, "etf")

    candidates = [
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: map_direct(
                ak.fund_etf_hist_sina(symbol=code),
                "etf_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=lambda: map_transform(
                ak.fund_etf_hist_em(
                    symbol=digits,
                    period="daily",
                    start_date=start_fmt,
                    end_date=end_fmt,
                    adjust="",
                ),
                "etf_daily",
                rename=_EM_CN_COLS,
                transforms=[scale_volume_lots_to_shares, scale_turnover_pct_to_ratio],
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="tencent",
            region="cn",
            fetcher=lambda: map_transform(
                fetch_tencent_http_daily(
                    code,
                    start_date=start_date,
                    end_date=end_date,
                    adjust="none",
                    run_coverage_guard=False,
                ),
                "etf_daily",
                transforms=[scale_volume_lots_to_shares],
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="yahoo",
            region="overseas",
            fetcher=lambda: map_direct(
                fetch_yahoo_daily(
                    yahoo_sym,
                    start_date,
                    end_date,
                    ["date", "open", "high", "low", "close", "volume"],
                ),
                "etf_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="stooq",
            region="overseas",
            fetcher=lambda: map_direct(
                fetch_stooq_daily(stooq_sym, start_date, end_date),
                "etf_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
    ]
    return get_router().fetch("etf_daily", candidates, allow_partial=allow_partial, source=source)


def _query_etf_daily(
    code: str,
    start_date: str | None,
    end_date: str | None,
    file_path: str,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[str, str]:
    res = _fetch_etf_daily_result(code, start_date, end_date, source=source, allow_partial=allow_partial)
    return format_csv_output(res.df, file_path, source_label=res.format_label(), warning=res.warning)


def _fetch_etf_nav_df(digits: str, start_date: str | None, end_date: str | None) -> pd.DataFrame:
    nav_raw = call_ak(
        ak,
        "fund_open_fund_info_em",
        serialize=True,
        symbol=digits,
        indicator="单位净值走势",
    )
    if nav_raw is None or nav_raw.empty:
        raise ValueError(f"No NAV data for ETF {digits}")
    if "净值日期" not in nav_raw.columns or "单位净值" not in nav_raw.columns:
        raise ValueError(f"ETF 单位净值列名不受支持: {list(nav_raw.columns)}")
    out = pd.DataFrame({
        "date": pd.to_datetime(nav_raw["净值日期"], errors="coerce").dt.strftime("%Y-%m-%d"),
        "nav": pd.to_numeric(nav_raw["单位净值"], errors="coerce"),
    }).dropna(subset=["date", "nav"])

    try:
        acc_raw = call_ak(
            ak,
            "fund_open_fund_info_em",
            serialize=True,
            symbol=digits,
            indicator="累计净值走势",
        )
        if acc_raw is not None and not acc_raw.empty and "净值日期" in acc_raw.columns and "累计净值" in acc_raw.columns:
            acc = pd.DataFrame({
                "date": pd.to_datetime(acc_raw["净值日期"], errors="coerce").dt.strftime("%Y-%m-%d"),
                "acc_nav": pd.to_numeric(acc_raw["累计净值"], errors="coerce"),
            }).dropna(subset=["date"])
            out = out.merge(acc.drop_duplicates(subset=["date"]), on="date", how="left")
    except Exception:
        out["acc_nav"] = pd.NA

    if "acc_nav" not in out.columns:
        out["acc_nav"] = pd.NA
    out = filter_by_date(out, start_date=start_date, end_date=end_date, date_col="date")
    if out.empty:
        raise ValueError(f"No NAV data for ETF {digits} between {start_date or '最早'} and {end_date or '最新'}")
    return out[["date", "nav", "acc_nav"]].drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)


def _query_etf_scale_df(code: str, digits: str, start_date: str | None, end_date: str | None) -> pd.DataFrame:
    if code.startswith("sz"):
        eff_end = end_date[:10] if end_date else datetime.now().strftime("%Y-%m-%d")
        eff_start = (
            start_date[:10]
            if start_date
            else (pd.Timestamp(eff_end) - timedelta(days=30)).strftime("%Y-%m-%d")
        )
        if eff_start > eff_end:
            raise ValueError(f"start_date({eff_start}) 不能晚于 end_date({eff_end})")
        frames: list[pd.DataFrame] = []
        cursor = pd.Timestamp(eff_start)
        stop = pd.Timestamp(eff_end)
        while cursor <= stop:
            chunk_end = min(cursor + timedelta(days=_SZSE_SCALE_CHUNK_DAYS - 1), stop)
            raw = ak.fund_scale_daily_szse(
                start_date=cursor.strftime("%Y%m%d"),
                end_date=chunk_end.strftime("%Y%m%d"),
                symbol="ETF",
            )
            if raw is not None and not raw.empty and "基金代码" in raw.columns:
                sub = raw[raw["基金代码"].astype(str).str.zfill(6) == digits].copy()
                if not sub.empty:
                    frames.append(sub)
            cursor = chunk_end + timedelta(days=1)
        if not frames:
            raise ValueError(f"No ETF scale data for {code} between {eff_start} and {eff_end}")
        df = pd.concat(frames, ignore_index=True).rename(
            columns={"日期": "date", "基金代码": "symbol", "基金简称": "name", "基金份额": "shares"}
        )
        df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
        df["shares"] = pd.to_numeric(df["shares"], errors="coerce")
        keep = [c for c in ("date", "symbol", "name", "shares") if c in df.columns]
        return df[keep].drop_duplicates(subset=["date", "symbol"]).sort_values("date").reset_index(drop=True)

    # 沪市 ETF 份额接口仅支持单日查询
    frames = []
    if start_date and end_date:
        span = (pd.Timestamp(end_date[:10]) - pd.Timestamp(start_date[:10])).days
        if span > _SSE_SCALE_MAX_DAYS:
            raise BusinessInputError(
                f"沪市 ETF 份额接口为单日接口，单次跨度 {span} 天超过上限 {_SSE_SCALE_MAX_DAYS} 天，请缩小起止区间"
            )
        for d in pd.date_range(start_date[:10], end_date[:10], freq="D"):
            if d.weekday() >= 5:
                continue
            d_str = d.strftime("%Y-%m-%d")
            try:
                raw = ak.fund_etf_scale_sse(date=d.strftime("%Y%m%d"))
            except Exception:
                continue
            if raw is not None and not raw.empty and "基金代码" in raw.columns:
                sub = raw[raw["基金代码"].astype(str).str.zfill(6) == digits].copy()
                if not sub.empty:
                    sub["date"] = d_str
                    frames.append(sub)
    else:
        target = to_compact_date(start_date or end_date) if (start_date or end_date) else ""
        raw = ak.fund_etf_scale_sse(date=target)
        if raw is not None and not raw.empty and "基金代码" in raw.columns:
            sub = raw[raw["基金代码"].astype(str).str.zfill(6) == digits].copy()
            if not sub.empty:
                if "统计日期" in sub.columns:
                    sub["date"] = pd.to_datetime(sub["统计日期"], errors="coerce").dt.strftime("%Y-%m-%d")
                elif target:
                    sub["date"] = f"{target[:4]}-{target[4:6]}-{target[6:8]}"
                else:
                    sub["date"] = datetime.now().strftime("%Y-%m-%d")
                frames.append(sub)
    if not frames:
        raise ValueError(f"No ETF scale data for {code}")
    df = pd.concat(frames, ignore_index=True).rename(
        columns={"基金代码": "symbol", "基金简称": "name", "总份额": "shares", "基金份额": "shares"}
    )
    if "shares" in df.columns:
        df["shares"] = pd.to_numeric(df["shares"], errors="coerce")
    keep = [c for c in ("date", "symbol", "name", "shares") if c in df.columns]
    return df[keep].drop_duplicates(subset=["date", "symbol"]).sort_values("date").reset_index(drop=True)


def query_etf(
    symbol: str,
    file_path: str,
    period: EtfPeriod = "daily",
    freq: str = "1",
    start_date: str | None = None,
    end_date: str | None = None,
    kind: EtfKind = "hist",
    source: str = "auto",
    allow_partial: bool | None = None,
):
    """查询 A 股场内 ETF 并输出 CSV。

    参数:
        symbol: ETF 代码,如 ``510300``/``sh510300``
        kind: ``hist`` 默认 / ``nav``(单位/累计净值) / ``scale``(每日份额) / ``premium``(折溢价率)
        period: ``daily`` 默认 / ``min``(仅 kind=hist)
        freq: 分钟粒度 1/5/15/30/60,默认 1
        start_date/end_date: ``YYYY-MM-DD``(min 必填)
        source: ``auto`` 默认 / 显式源名(仅 kind=hist)
        allow_partial: 覆盖不足时降级返回最宽可用数据并标 Warning
    """
    code = _normalize_etf_code(symbol)
    digits = _etf_digits(code)
    if kind not in ("hist", "nav", "scale", "premium"):
        raise ValueError(f"Unsupported etf kind: {kind}, use 'hist', 'nav', 'scale', or 'premium'")
    if start_date and end_date and start_date[:10] > end_date[:10]:
        raise ValueError(f"start_date({start_date}) 不能晚于 end_date({end_date})")

    if kind == "nav":
        df = _fetch_etf_nav_df(digits, start_date, end_date)
        return format_csv_output(df, file_path, source_label="eastmoney")
    if kind == "scale":
        df = _query_etf_scale_df(code, digits, start_date, end_date)
        return format_csv_output(df, file_path, source_label="szse" if code.startswith("sz") else "sse")
    if kind == "premium":
        hist_res = _fetch_etf_daily_result(code, start_date, end_date, source=source, allow_partial=allow_partial)
        nav_df = _fetch_etf_nav_df(digits, start_date, end_date)
        hist_df = hist_res.df[["date", "close"]].copy()
        hist_df["close"] = pd.to_numeric(hist_df["close"], errors="coerce")
        merged = hist_df.merge(nav_df, on="date", how="inner")
        if merged.empty:
            raise ValueError(f"No overlapping hist/nav dates for ETF {symbol} premium calculation")
        merged["premium_rate"] = (merged["close"] - merged["nav"]) / merged["nav"]
        merged = merged[["date", "close", "nav", "acc_nav", "premium_rate"]].sort_values("date").reset_index(drop=True)
        return format_csv_output(merged, file_path, source_label=f"{hist_res.source}+eastmoney", warning=hist_res.warning)

    validate_period(period)
    if period == "min":
        return _query_etf_min(code, freq, start_date, end_date, file_path, source=source, allow_partial=allow_partial)
    return _query_etf_daily(code, start_date, end_date, file_path, source=source, allow_partial=allow_partial)
