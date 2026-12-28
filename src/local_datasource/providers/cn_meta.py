"""A 股元数据 provider：复权因子、历史指数成分股（沪深300/中证500/上证50）、证监会行业分类。

首选 Baostock（独立子进程硬超时隔离）；最新指数成分股（date 缺省时）支持回退中证官网 akshare 接口。
"""
from __future__ import annotations

from typing import Literal

import akshare as ak
import pandas as pd

from local_datasource.formatters import format_csv_output
from local_datasource.providers.router import SourceCandidate, get_router
from local_datasource.providers.schema import to_baostock_symbol
from local_datasource.providers.sources import (
    fetch_baostock_adjust_factor,
    fetch_baostock_constituents,
    fetch_baostock_industry,
)


CnMetaKind = Literal["adjust_factor", "hs300_cons", "zz500_cons", "sz50_cons", "industry"]

_CONS_INDEX_MAP: dict[str, tuple[Literal["hs300", "zz500", "sz50"], str]] = {
    "hs300_cons": ("hs300", "000300"),
    "zz500_cons": ("zz500", "000905"),
    "sz50_cons": ("sz50", "000016"),
}

_VALID_KINDS = ("adjust_factor", "hs300_cons", "zz500_cons", "sz50_cons", "industry")


def _normalize_csindex_code(val: object) -> str:
    raw = str(val).strip().zfill(6)
    try:
        return to_baostock_symbol(raw)
    except ValueError:
        return raw


def _fetch_csindex_cons(index_code: str) -> pd.DataFrame:
    df = ak.index_stock_cons_csindex(symbol=index_code)
    if df is None or df.empty:
        return pd.DataFrame(columns=["update_date", "code", "code_name"])
    date_col = next((c for c in ("日期", "date") if c in df.columns), None)
    code_col = next((c for c in ("成分券代码", "品种代码", "code") if c in df.columns), None)
    name_col = next((c for c in ("成分券名称", "品种名称", "code_name") if c in df.columns), None)
    if not code_col:
        raise ValueError(f"中证成分股列名不受支持: {list(df.columns)}")
    out = pd.DataFrame({
        "update_date": (
            pd.to_datetime(df[date_col], errors="coerce").dt.strftime("%Y-%m-%d")
            if date_col
            else ""
        ),
        "code": df[code_col].map(_normalize_csindex_code),
        "code_name": df[name_col].astype(str) if name_col else "",
    })
    return out.reset_index(drop=True)


def query_cn_meta(
    kind: CnMetaKind,
    file_path: str,
    ticker: str | None = None,
    date: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[str, str]:
    """查询 A 股复权因子、历史指数成分股或证监会行业分类并输出 CSV。"""
    if kind not in _VALID_KINDS:
        raise ValueError(f"Unsupported cn_meta kind: {kind}, use one of {list(_VALID_KINDS)}")

    source_label: str | None = "baostock"
    if kind == "adjust_factor":
        if not ticker or not str(ticker).strip():
            raise ValueError("kind=adjust_factor 需要 ticker（如 600519 或 sh600519）")
        if date is not None:
            raise ValueError("date 仅在成分股/行业分类 kind 时有效, kind=adjust_factor 请用 start_date/end_date")
        bs_code = to_baostock_symbol(ticker)
        df = fetch_baostock_adjust_factor(bs_code, start_date=start_date, end_date=end_date)
        if df.empty:
            raise ValueError(f"No adjust factor data for {ticker}")
        return format_csv_output(df, file_path, source_label=source_label)

    if start_date is not None or end_date is not None:
        raise ValueError(f"start_date/end_date 仅在 kind=adjust_factor 时有效, kind={kind} 请用 date")

    if kind in _CONS_INDEX_MAP:
        if ticker is not None:
            raise ValueError(f"ticker 仅在 adjust_factor/industry 时有效, kind={kind} 不支持")
        bs_kind, cs_code = _CONS_INDEX_MAP[kind]
        candidates = [
            SourceCandidate(
                vendor="baostock",
                region="cn",
                fetcher=lambda: fetch_baostock_constituents(bs_kind, date=date),
                use_timeout=False,
            ),
        ]
        if not date:
            candidates.append(
                SourceCandidate(
                    vendor="csindex",
                    region="cn",
                    fetcher=lambda: _fetch_csindex_cons(cs_code),
                )
            )
        res = get_router().fetch(f"cn_meta_{kind}", candidates)
        return format_csv_output(res.df, file_path, source_label=res.format_label(), warning=res.warning)

    # kind == "industry"
    bs_code = to_baostock_symbol(ticker) if ticker and str(ticker).strip() else None
    df = fetch_baostock_industry(bs_code=bs_code, date=date)
    if df.empty:
        raise ValueError(f"No industry data returned (ticker={ticker}, date={date})")
    return format_csv_output(df, file_path, source_label=source_label)
