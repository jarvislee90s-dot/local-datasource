"""A股场内 ETF provider:日线(5 源路由)+ 分钟(3 源路由 + 高频前置护栏)。

新浪 ETF 日线源无复权参数,返回原始价格(已在 SKILL.md 注意中明示)。
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

import akshare as ak
import pandas as pd

from local_datasource.formatters import format_csv_output
from local_datasource.providers.common import (
    fetch_tencent_minute,
    fetch_yahoo_daily,
    guard_cn_minute_slots,
    require_minute_range,
    to_compact_date,
    validate_period,
)
from local_datasource.providers.router import SourceCandidate, get_router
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
) -> tuple[str, str]:
    require_minute_range(start_date, end_date)
    guard_preflight_minute_span(freq, start_date, end_date)
    assert start_date is not None and end_date is not None

    digits = _etf_digits(code)
    freq_str = str(freq).lstrip("m")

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
        raw = fetch_tencent_http_min(code, freq=freq_str)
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
    res = get_router().fetch("etf_min", candidates)
    return format_csv_output(res.df, file_path, source_label=res.format_label())


def _query_etf_daily(
    code: str,
    start_date: str | None,
    end_date: str | None,
    file_path: str,
) -> tuple[str, str]:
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
                fetch_tencent_http_daily(code, start_date=start_date, end_date=end_date, adjust="none"),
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
    res = get_router().fetch("etf_daily", candidates)
    return format_csv_output(res.df, file_path, source_label=res.format_label())


def query_etf(
    symbol: str,
    file_path: str,
    period: EtfPeriod = "daily",
    freq: str = "1",
    start_date: str | None = None,
    end_date: str | None = None,
):
    """查询 A 股场内 ETF 并输出 CSV。

    参数:
        symbol: ETF 代码,如 ``510300``/``sh510300``
        period: ``daily`` 默认 / ``min``
        freq: 分钟粒度 1/5/15/30/60,默认 1
        start_date/end_date: ``YYYY-MM-DD``(min 必填)
    """
    code = _normalize_etf_code(symbol)
    validate_period(period)

    if period == "min":
        return _query_etf_min(code, freq, start_date, end_date, file_path)
    return _query_etf_daily(code, start_date, end_date, file_path)
