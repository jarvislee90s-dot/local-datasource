"""Canonical dataset schemas, column mappers, preflight minute guard, and symbol converters."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
import re

import pandas as pd

from local_datasource.providers.common import SchemaDriftError, filter_by_date, filter_by_datetime


@dataclass(frozen=True)
class DatasetSchema:
    name: str
    time_col: str
    required_cols: tuple[str, ...]
    optional_cols: tuple[str, ...] = ()


CANONICAL_SCHEMAS: dict[str, DatasetSchema] = {
    "stock_daily": DatasetSchema(
        name="stock_daily",
        time_col="date",
        required_cols=("date", "open", "high", "low", "close", "volume"),
        optional_cols=("amount", "amplitude", "pct_chg", "chg", "turnover"),
    ),
    "stock_min": DatasetSchema(
        name="stock_min",
        time_col="datetime",
        required_cols=("datetime", "open", "high", "low", "close", "volume"),
        optional_cols=("amount",),
    ),
    "etf_daily": DatasetSchema(
        name="etf_daily",
        time_col="date",
        required_cols=("date", "open", "high", "low", "close", "volume"),
        optional_cols=("amount", "pct_chg", "turnover"),
    ),
    "etf_min": DatasetSchema(
        name="etf_min",
        time_col="datetime",
        required_cols=("datetime", "open", "high", "low", "close", "volume"),
        optional_cols=("amount",),
    ),
    "index_daily": DatasetSchema(
        name="index_daily",
        time_col="date",
        required_cols=("date", "open", "high", "low", "close", "volume"),
        optional_cols=("amount",),
    ),
    "index_min": DatasetSchema(
        name="index_min",
        time_col="datetime",
        required_cols=("datetime", "open", "high", "low", "close", "volume"),
        optional_cols=("amount",),
    ),
    "futures_daily": DatasetSchema(
        name="futures_daily",
        time_col="date",
        required_cols=("date", "open", "high", "low", "close", "volume", "hold", "settle"),
        optional_cols=(),
    ),
    "fx_daily": DatasetSchema(
        name="fx_daily",
        time_col="date",
        required_cols=("date", "close"),
        optional_cols=("open", "high", "low", "volume"),
    ),
    "global_index_daily": DatasetSchema(
        name="global_index_daily",
        time_col="date",
        required_cols=("date", "open", "high", "low", "close"),
        optional_cols=("volume",),
    ),
}

_MINUTE_LIMIT_DAYS: dict[int, int] = {
    1: 10,
    5: 60,
    15: 180,
    30: 180,
    60: 730,
}

_SOURCE_MINUTE_LIMIT_DAYS: dict[str, dict[int, int]] = {
    "sina": {
        1: 15,
        5: 90,
        15: 240,
        30: 365,
        60: 800,
    },
    "baostock": {
        5: 3650,
        15: 3650,
        30: 3650,
        60: 3650,
    },
    "tencent": _MINUTE_LIMIT_DAYS,
    "eastmoney": _MINUTE_LIMIT_DAYS,
}


def _parse_minute_freq(freq: str) -> int:
    normalized = str(freq).strip().lower()
    if normalized in ("1h", "60m", "60min", "60"):
        return 60
    if normalized.endswith("min"):
        normalized = normalized[:-3]
    elif normalized.endswith("m"):
        normalized = normalized[:-1]
    try:
        val = int(normalized)
    except ValueError as exc:
        raise ValueError(f"Unsupported minute freq: {freq}") from exc
    if val not in _MINUTE_LIMIT_DAYS:
        raise ValueError(f"Unsupported minute freq: {freq}, supported: 1, 5, 15, 30, 60")
    return val


def guard_preflight_minute_span(
    freq: str,
    start_date: str | None,
    end_date: str | None,
    *,
    source: str = "auto",
) -> None:
    """高频前置护栏: 在发起网络请求前拦截超出免费源合理跨度的分钟查询。"""
    if not start_date or not end_date:
        return
    freq_min = _parse_minute_freq(freq)
    src = (source or "auto").strip().lower()

    if src == "baostock" and freq_min == 1:
        from local_datasource.providers.router import BusinessInputError

        raise BusinessInputError(
            "Baostock 不支持 1 分钟线，请改用 5/15/30/60 分钟或 source='sina'"
        )

    limits = _SOURCE_MINUTE_LIMIT_DAYS.get(src, _MINUTE_LIMIT_DAYS)
    limit_days = limits.get(freq_min, _MINUTE_LIMIT_DAYS[freq_min])

    start_dt = datetime.strptime(start_date[:10], "%Y-%m-%d")
    end_dt = datetime.strptime(end_date[:10], "%Y-%m-%d")
    span_days = (end_dt - start_dt).days

    if span_days > limit_days:
        from local_datasource.providers.router import BusinessInputError

        trading_days = max(1, int(span_days * 252 / 365))
        bars_per_day = max(1, 240 // freq_min)
        est_bars = trading_days * bars_per_day
        raise BusinessInputError(
            f"高频前置护栏: {freq_min} 分钟线请求跨度 {span_days} 天（估算约 {est_bars} 条），"
            f"超过 source={src or 'auto'} 单次上限 {limit_days} 天。"
            f"A 股个股 5/15/30/60 分钟多年历史可显式指定 source='baostock'，"
            f"或改用 period='daily' + align_series 降频分析 / 缩小起止区间，"
            f"超长高频数据请从 Wind/终端导出补数。"
        )


def _get_schema(schema_name: str) -> DatasetSchema:
    if schema_name not in CANONICAL_SCHEMAS:
        raise ValueError(f"Unknown canonical schema: {schema_name}")
    return CANONICAL_SCHEMAS[schema_name]


def map_direct(
    df: pd.DataFrame | None,
    schema_name: str,
    *,
    rename: dict[str, str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """直接映射为规范 schema: 重命名 -> 必选列校验 -> 区间过滤 -> 升序排列 -> 核心列前置。"""
    if df is None or df.empty:
        return pd.DataFrame()
    schema = _get_schema(schema_name)
    out = df.copy()
    if rename:
        out = out.rename(columns=rename)

    missing = [c for c in schema.required_cols if c not in out.columns]
    if missing:
        raise SchemaDriftError(
            f"Schema {schema_name} 列漂移: 缺少必需列 {missing}，当前列为 {list(out.columns)}"
        )

    if schema.time_col == "datetime":
        out = filter_by_datetime(out, start_date=start_date, end_date=end_date, dt_col=schema.time_col)
    else:
        out = filter_by_date(out, start_date=start_date, end_date=end_date, date_col=schema.time_col)

    out = out.sort_values(schema.time_col, ascending=True).reset_index(drop=True)

    core_cols = list(schema.required_cols)
    extra_cols = [c for c in out.columns if c not in schema.required_cols]
    return out[core_cols + extra_cols]


def map_transform(
    df: pd.DataFrame | None,
    schema_name: str,
    *,
    rename: dict[str, str] | None = None,
    transforms: Sequence[Callable[[pd.DataFrame], pd.DataFrame]] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """带转换的规范映射: 重命名 -> 依次执行 transforms -> 走 map_direct 校验与排序。"""
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if rename:
        out = out.rename(columns=rename)
    if transforms:
        for fn in transforms:
            out = fn(out)
    return map_direct(out, schema_name, start_date=start_date, end_date=end_date)


def scale_volume_lots_to_shares(df: pd.DataFrame) -> pd.DataFrame:
    """将成交量从手(lots)换算为股(shares, * 100)。"""
    out = df.copy()
    if "volume" in out.columns:
        out["volume"] = pd.to_numeric(out["volume"], errors="coerce") * 100
    return out


def scale_turnover_pct_to_ratio(df: pd.DataFrame) -> pd.DataFrame:
    """将百分比换手率(如 0.36)换算为小数比例(如 0.0036)。"""
    out = df.copy()
    if "turnover" in out.columns:
        out["turnover"] = pd.to_numeric(out["turnover"], errors="coerce") / 100.0
    return out


def ensure_volume_column(df: pd.DataFrame) -> pd.DataFrame:
    """若缺失 volume 列则补 0.0。"""
    out = df.copy()
    if "volume" not in out.columns:
        out["volume"] = 0.0
    return out


def adjust_ohlc_by_adj_close(df: pd.DataFrame) -> pd.DataFrame:
    """按 adj close / close 比例等比缩放 open/high/low/close。"""
    out = df.copy()
    adj_col = "adj close" if "adj close" in out.columns else ("adj_close" if "adj_close" in out.columns else None)
    if adj_col is None or "close" not in out.columns:
        return out

    close = pd.to_numeric(out["close"], errors="coerce")
    adj_close = pd.to_numeric(out[adj_col], errors="coerce")
    factor = (adj_close / close).where(close != 0, 1.0)
    for col in ("open", "high", "low", "close"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce") * factor
    return out


def _split_cn_symbol(code: str, market: str = "a") -> tuple[str, str]:
    raw = code.strip().lower()
    m = re.match(r"^(sh|sz|bj)\.?(\d{6})$", raw)
    if m:
        return m.group(1), m.group(2)
    m2 = re.match(r"^(\d{6})\.(sh|sz|bj|ss)$", raw)
    if m2:
        prefix = "sh" if m2.group(2) == "ss" else m2.group(2)
        return prefix, m2.group(1)
    if re.match(r"^\d{6}$", raw):
        if market == "index":
            if raw.startswith("399"):
                return "sz", raw
            return "sh", raw
        if raw.startswith(("6", "5")):
            return "sh", raw
        if raw.startswith(("0", "1", "2", "3")):
            return "sz", raw
        return "bj", raw
    raise ValueError(f"Invalid A-share symbol: {code}")


def to_yahoo_symbol(code: str, market: str) -> str:
    mkt = market.strip().lower()
    if mkt in ("a", "etf", "index"):
        prefix, digits = _split_cn_symbol(code, mkt)
        suffix = {"sh": "SS", "sz": "SZ", "bj": "BJ"}[prefix]
        return f"{digits}.{suffix}"
    if mkt == "hk":
        raw = code.strip().lower().removeprefix("hk").removesuffix(".hk")
        digits = raw.lstrip("0") or "0"
        return f"{digits.zfill(4)}.HK"
    if mkt == "us":
        return code.strip().upper().removesuffix(".US")
    raise ValueError(f"Unsupported market for Yahoo symbol: {market}")


def to_stooq_symbol(code: str, market: str) -> str:
    mkt = market.strip().lower()
    if mkt in ("a", "etf"):
        _, digits = _split_cn_symbol(code, mkt)
        return f"{digits}.cn"
    if mkt == "index":
        _, digits = _split_cn_symbol(code, mkt)
        if digits == "000001":
            return "^shc"
        return f"{digits}.cn"
    if mkt == "hk":
        raw = code.strip().lower().removeprefix("hk").removesuffix(".hk")
        digits = raw.lstrip("0") or "0"
        return f"{digits}.hk"
    if mkt == "us":
        raw = code.strip().lower().removesuffix(".us")
        return f"{raw}.us"
    if mkt == "fx":
        raw = code.strip().lower()
        if raw.endswith("=x"):
            raw = raw[:-2]
        return raw
    raise ValueError(f"Unsupported market for Stooq symbol: {market}")


def to_baostock_symbol(code: str) -> str:
    prefix, digits = _split_cn_symbol(code)
    return f"{prefix}.{digits}"
