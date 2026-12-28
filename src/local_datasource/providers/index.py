"""国内指数 provider:沪深指数(7 源日线 + 3 源分钟)+ 中证系列(官网/东财 2 源日线)。

中证系列(930xxx/950xxx)新浪源不可用(实测),走中证官网源或东财回退;
官网源无分钟数据,请求 period=min 直接报错说明。
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

import akshare as ak

from local_datasource.formatters import format_csv_output
from local_datasource.providers.ak_compat import call_ak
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
    ensure_volume_column,
    guard_preflight_minute_span,
    map_direct,
    map_transform,
    to_baostock_symbol,
    to_stooq_symbol,
    to_yahoo_symbol,
)
from local_datasource.providers.sources import (
    fetch_baostock_daily,
    fetch_sohu_http_daily,
    fetch_stooq_daily,
    fetch_tencent_http_min,
)


IndexPeriod = Literal["daily", "min"]

_EM_CN_COLS: dict[str, str] = {
    "日期": "date",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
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


def _normalize_index_code(symbol: str) -> tuple[str, str]:
    """指数代码归一,返回 ``(查询代码, 系列)``。

    - ``000xxx`` → ``sh000xxx``(新浪);``399xxx`` → ``sz399xxx``(新浪)
    - ``93xxxx``/``95xxxx`` 中证系列 → 纯 6 位(中证官网),已带 sh/sz 前缀也归到官网
    """
    s = re.sub(r"\.(sh|sz|csi)$", "", str(symbol).strip().lower(), flags=re.IGNORECASE)
    m = re.fullmatch(r"(sh|sz)(\d{6})", s)
    digits = m.group(2) if m else s
    if re.fullmatch(r"9[35]\d{4}", digits):
        return digits, "csindex"
    if m:
        if not (digits.startswith("000") or digits.startswith("399")):
            raise ValueError(f"Unrecognized index code: {symbol}(示例: 000852 / 930050 / sh000300)")
        return s, "sina"
    if re.fullmatch(r"000\d{3}", digits):
        return f"sh{digits}", "sina"
    if re.fullmatch(r"399\d{3}", digits):
        return f"sz{digits}", "sina"
    raise ValueError(f"Unrecognized index code: {symbol}(示例: 000852 / 930050 / sh000300)")


def _index_digits(code: str) -> str:
    return re.sub(r"^(sh|sz)", "", code, flags=re.IGNORECASE)


def _query_index_min(
    code: str,
    series: str,
    freq: str,
    start_date: str | None,
    end_date: str | None,
    file_path: str,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[str, str]:
    if series == "csindex":
        raise ValueError("中证系列官网源无分钟数据,仅支持日线;沪深指数(000/399 开头)支持分钟")
    require_minute_range(start_date, end_date)
    guard_preflight_minute_span(freq, start_date, end_date, source=source)
    assert start_date is not None and end_date is not None

    digits = _index_digits(code)
    freq_str = str(freq).strip().lower().strip("m")

    def _fetch_em_min():
        raw = call_ak(
            ak,
            "index_zh_hist_min_em",
            "index_zh_a_hist_min_em",
            symbol=digits,
            period=freq_str,
            start_date=f"{start_date} 09:30:00",
            end_date=f"{end_date} 15:00:00",
        )
        if raw is not None and not raw.empty:
            raw = raw.rename(columns=_EM_MIN_COLS)
            if "datetime" in raw.columns:
                raw = guard_cn_minute_slots(
                    raw, start_date, end_date, freq=freq,
                    dt_col="datetime", source="东财", bar_stamp="end",
                )
        return map_direct(
            raw,
            "index_min",
            start_date=start_date,
            end_date=end_date,
        )

    def _fetch_tx_min():
        raw = fetch_tencent_http_min(code, freq=freq_str, start_date=start_date, end_date=end_date)
        if raw is not None and not raw.empty and "datetime" in raw.columns:
            raw = guard_cn_minute_slots(
                raw, start_date, end_date, freq=freq,
                dt_col="datetime", source="腾讯", bar_stamp="end",
            )
        return map_direct(
            raw,
            "index_min",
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
    res = get_router().fetch("index_min", candidates, allow_partial=allow_partial, source=source)
    return format_csv_output(res.df, file_path, source_label=res.format_label(), warning=res.warning)


def _query_index_sina_daily(
    code: str,
    start_date: str | None,
    end_date: str | None,
    file_path: str,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[str, str]:
    digits = _index_digits(code)
    start_fmt = to_compact_date(start_date) if start_date else "19900101"
    end_fmt = to_compact_date(end_date) if end_date else datetime.now().strftime("%Y%m%d")
    yahoo_sym = to_yahoo_symbol(code, "index")
    stooq_sym = to_stooq_symbol(code, "index")
    bs_sym = to_baostock_symbol(code)

    candidates = [
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: map_direct(
                call_ak(ak, "index_zh_daily_sina", "stock_zh_index_daily", symbol=code),
                "index_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=lambda: map_direct(
                call_ak(
                    ak,
                    "index_zh_hist_em",
                    "index_zh_a_hist",
                    symbol=digits,
                    period="daily",
                    start_date=start_fmt,
                    end_date=end_fmt,
                ),
                "index_daily",
                rename=_EM_CN_COLS,
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="tencent",
            region="cn",
            fetcher=lambda: map_transform(
                call_ak(
                    ak,
                    "index_zh_daily_tx",
                    "stock_zh_index_daily_tx",
                    symbol=code,
                    start_date=start_fmt,
                    end_date=end_fmt,
                ),
                "index_daily",
                transforms=[ensure_volume_column],
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="sohu",
            region="cn",
            fetcher=lambda: map_direct(
                fetch_sohu_http_daily(f"zs_{digits}", start_date, end_date),
                "index_daily",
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
                "index_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="stooq",
            region="overseas",
            fetcher=lambda: map_transform(
                fetch_stooq_daily(stooq_sym, start_date, end_date),
                "index_daily",
                transforms=[ensure_volume_column],
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="baostock",
            region="cn",
            fetcher=lambda: map_direct(
                fetch_baostock_daily(bs_sym, start_date, end_date, adjust="none"),
                "index_daily",
                start_date=start_date,
                end_date=end_date,
            ),
            use_timeout=False,
        ),
    ]
    res = get_router().fetch("index_daily", candidates, allow_partial=allow_partial, source=source)
    return format_csv_output(res.df, file_path, source_label=res.format_label(), warning=res.warning)


def _query_index_csindex_daily(
    code: str,
    start_date: str | None,
    end_date: str | None,
    file_path: str,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[str, str]:
    start = to_compact_date(start_date) if start_date else "19900101"
    end = to_compact_date(end_date) if end_date else datetime.now().strftime("%Y%m%d")

    candidates = [
        SourceCandidate(
            vendor="csindex",
            region="cn",
            fetcher=lambda: call_ak(
                ak, "index_hist_csindex", "stock_zh_index_hist_csindex",
                symbol=code, start_date=start, end_date=end,
            ),
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=lambda: map_direct(
                call_ak(
                    ak,
                    "index_zh_hist_em",
                    "index_zh_a_hist",
                    symbol=code,
                    period="daily",
                    start_date=start,
                    end_date=end,
                ),
                "index_daily",
                rename=_EM_CN_COLS,
                start_date=start_date,
                end_date=end_date,
            ),
        ),
    ]
    res = get_router().fetch("index_csindex_daily", candidates, allow_partial=allow_partial, source=source)
    return format_csv_output(res.df, file_path, source_label=res.format_label(), warning=res.warning)


def query_index(
    symbol: str,
    file_path: str,
    period: IndexPeriod = "daily",
    freq: str = "1",
    start_date: str | None = None,
    end_date: str | None = None,
    source: str = "auto",
    allow_partial: bool | None = None,
):
    """查询国内指数并输出 CSV。

    参数:
        symbol: 指数代码,如 ``000852``/``sh000300``/``930050``
        period: ``daily`` 默认 / ``min``(沪深指数,多源路由)
        freq: 分钟粒度 1/5/15/30/60,默认 1
        start_date/end_date: ``YYYY-MM-DD``(min 必填)
        source: ``auto`` 默认 / 显式源名
        allow_partial: 覆盖不足时降级返回最宽可用数据并标 Warning
    """
    code, series = _normalize_index_code(symbol)
    validate_period(period)

    if period == "min":
        return _query_index_min(code, series, freq, start_date, end_date, file_path, source=source, allow_partial=allow_partial)
    if series == "sina":
        return _query_index_sina_daily(code, start_date, end_date, file_path, source=source, allow_partial=allow_partial)
    return _query_index_csindex_daily(code, start_date, end_date, file_path, source=source, allow_partial=allow_partial)
