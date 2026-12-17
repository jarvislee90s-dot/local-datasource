"""轻量 HTTP 与懒加载 Baostock 数据源适配器。"""
from __future__ import annotations

import io
import pandas as pd
import requests

from local_datasource.config import load_config
from local_datasource.providers.common import filter_by_date
from local_datasource.providers.router import EmptySourceError


_HEADERS: dict[str, str] = {"User-Agent": "Mozilla/5.0"}
_TIMEOUT: float = 15.0


def _request_timeout() -> float:
    timeout = float(load_config().routing.timeout_seconds)
    return timeout if timeout > 0 else _TIMEOUT

_TENCENT_DAILY_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_TENCENT_MIN_URL = "https://ifzq.gtimg.cn/appstock/app/kline/mkline"
_SOHU_DAILY_URL = "https://q.stock.sohu.com/hisHq"
_STOOQ_DAILY_URL = "https://stooq.com/q/d/l/"


def _to_numeric(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for col in cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def fetch_tencent_http_daily(
    symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """从腾讯财经 HTTP 接口拉取日线数据。"""
    cols = ["date", "open", "close", "high", "low", "volume"]
    adj = (adjust or "none").lower()
    adj_param = adj if adj in ("qfq", "hfq") else ""
    start_str = start_date or ""
    end_str = end_date or ""
    param = f"{symbol},day,{start_str},{end_str},640,{adj_param}"

    resp = requests.get(
        _TENCENT_DAILY_URL,
        params={"param": param},
        headers=_HEADERS,
        timeout=_request_timeout(),
    )
    resp.raise_for_status()
    payload = resp.json()

    symbol_data = (payload.get("data") or {}).get(symbol) or {}
    if adj_param:
        rows = symbol_data.get(f"{adj_param}day") or []
        if not rows:
            raise EmptySourceError(f"tencent 缺少 {adj_param}day 复权数据")
    else:
        rows = symbol_data.get("day") or []
    if not rows:
        return pd.DataFrame(columns=cols)

    parsed = [row[:6] for row in rows if isinstance(row, (list, tuple)) and len(row) >= 6]
    if not parsed:
        return pd.DataFrame(columns=cols)

    df = pd.DataFrame(parsed, columns=cols)
    df = _to_numeric(df, ["open", "close", "high", "low", "volume"])
    if start_date or end_date:
        df = filter_by_date(df, start_date=start_date, end_date=end_date, date_col="date")
    return df.reset_index(drop=True)


def _format_tencent_min_time(raw: object) -> str:
    s = str(raw).strip()
    if len(s) >= 12 and s[:12].isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}:00"
    return s


def fetch_tencent_http_min(
    symbol: str,
    freq: str = "5",
    count: int = 320,
) -> pd.DataFrame:
    """从腾讯财经 HTTP 接口拉取分钟线数据。"""
    cols = ["datetime", "open", "close", "high", "low", "volume"]
    freq_num = str(freq).lstrip("m")
    key = f"m{freq_num}"
    param = f"{symbol},{key},,{count}"

    resp = requests.get(
        _TENCENT_MIN_URL,
        params={"param": param},
        headers=_HEADERS,
        timeout=_request_timeout(),
    )
    resp.raise_for_status()
    payload = resp.json()

    symbol_data = (payload.get("data") or {}).get(symbol) or {}
    rows = symbol_data.get(key) or []
    if not rows:
        return pd.DataFrame(columns=cols)

    parsed = [row[:6] for row in rows if isinstance(row, (list, tuple)) and len(row) >= 6]
    if not parsed:
        return pd.DataFrame(columns=cols)

    df = pd.DataFrame(parsed, columns=cols)
    df["datetime"] = df["datetime"].map(_format_tencent_min_time)
    df = _to_numeric(df, ["open", "close", "high", "low", "volume"])
    return df.reset_index(drop=True)


def fetch_sohu_http_daily(
    symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """从搜狐财经 HTTP 接口拉取日线数据。"""
    cols = ["date", "open", "close", "low", "high", "volume"]
    params = {
        "code": symbol,
        "start": start_date.replace("-", "") if start_date else "",
        "end": end_date.replace("-", "") if end_date else "",
        "stat": 1,
        "order": "A",
        "period": "d",
        "rt": "json",
    }

    resp = requests.get(
        _SOHU_DAILY_URL,
        params=params,
        headers=_HEADERS,
        timeout=_request_timeout(),
    )
    resp.raise_for_status()
    payload = resp.json()

    if not isinstance(payload, list) or not payload:
        return pd.DataFrame(columns=cols)
    first = payload[0]
    if not isinstance(first, dict) or first.get("status") != 0:
        return pd.DataFrame(columns=cols)

    hq_rows = first.get("hq") or []
    parsed = [
        [row[0], row[1], row[2], row[5], row[6], row[7]]
        for row in hq_rows
        if isinstance(row, (list, tuple)) and len(row) >= 8
    ]
    if not parsed:
        return pd.DataFrame(columns=cols)

    df = pd.DataFrame(parsed, columns=cols)
    df = _to_numeric(df, ["open", "close", "low", "high", "volume"])
    df = df.sort_values("date").reset_index(drop=True)
    return df


def fetch_stooq_daily(
    symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """从 Stooq CSV 接口拉取日线数据。"""
    cols = ["date", "open", "high", "low", "close", "volume"]
    params: dict[str, str] = {"s": symbol, "i": "d"}
    if start_date:
        params["d1"] = start_date.replace("-", "")
    if end_date:
        params["d2"] = end_date.replace("-", "")

    resp = requests.get(
        _STOOQ_DAILY_URL,
        params=params,
        headers=_HEADERS,
        timeout=_request_timeout(),
    )
    resp.raise_for_status()
    text = resp.text or ""

    if "Exceeded" in text or "exceeded" in text.lower():
        raise ConnectionError("Stooq rate limit exceeded: Exceeded daily hits limit")

    if not text.strip() or "No data" in text:
        return pd.DataFrame(columns=cols)

    df = pd.read_csv(io.StringIO(text))
    if df.empty:
        return pd.DataFrame(columns=cols)

    df.columns = [str(c).strip().lower() for c in df.columns]
    available = [c for c in cols if c in df.columns]
    df = df[available].copy()
    df = _to_numeric(df, ["open", "high", "low", "close", "volume"])
    if "date" in df.columns and (start_date or end_date):
        df = filter_by_date(df, start_date=start_date, end_date=end_date, date_col="date")
    return df.reset_index(drop=True)


def _baostock_adjust_flag(adjust: str | None) -> str:
    adj = (adjust or "none").lower()
    if adj == "hfq":
        return "1"
    if adj == "qfq":
        return "2"
    return "3"


def _format_baostock_min_time(raw: object) -> str:
    s = str(raw).strip()
    if len(s) >= 14 and s[:14].isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}:{s[12:14]}"
    return s


def fetch_baostock_daily(
    bs_code: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """懒加载 Baostock 拉取 A 股日线数据。"""
    import baostock as bs

    login_res = bs.login()
    if getattr(login_res, "error_code", "0") != "0":
        raise ConnectionError(f"Baostock login failed: {getattr(login_res, 'error_msg', '')}")

    try:
        fields = "date,open,high,low,close,volume,amount,turn,pctChg"
        rs = bs.query_history_k_data_plus(
            bs_code,
            fields,
            start_date=start_date or "",
            end_date=end_date or "",
            frequency="d",
            adjustflag=_baostock_adjust_flag(adjust),
        )
        if getattr(rs, "error_code", "0") != "0":
            raise ConnectionError(f"Baostock query failed: {getattr(rs, 'error_msg', '')}")

        rows: list[list[str]] = []
        while rs.next():
            rows.append(rs.get_row_data())

        df = pd.DataFrame(rows, columns=rs.fields)
        if df.empty:
            return df
        return _to_numeric(df, ["open", "high", "low", "close", "volume", "amount", "turn", "pctChg"])
    finally:
        bs.logout()


def fetch_baostock_min(
    bs_code: str,
    freq: str = "5",
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "none",
) -> pd.DataFrame:
    """懒加载 Baostock 拉取 A 股分钟线数据。"""
    import baostock as bs

    login_res = bs.login()
    if getattr(login_res, "error_code", "0") != "0":
        raise ConnectionError(f"Baostock login failed: {getattr(login_res, 'error_msg', '')}")

    try:
        fields = "time,open,high,low,close,volume,amount"
        freq_str = str(freq).lstrip("m")
        rs = bs.query_history_k_data_plus(
            bs_code,
            fields,
            start_date=start_date or "",
            end_date=end_date or "",
            frequency=freq_str,
            adjustflag=_baostock_adjust_flag(adjust),
        )
        if getattr(rs, "error_code", "0") != "0":
            raise ConnectionError(f"Baostock query failed: {getattr(rs, 'error_msg', '')}")

        rows: list[list[str]] = []
        while rs.next():
            rows.append(rs.get_row_data())

        df = pd.DataFrame(rows, columns=rs.fields)
        if "time" in df.columns:
            df = df.rename(columns={"time": "datetime"})
        if df.empty:
            return df

        if "datetime" in df.columns:
            df["datetime"] = df["datetime"].map(_format_baostock_min_time)
        return _to_numeric(df, ["open", "high", "low", "close", "volume", "amount"])
    finally:
        bs.logout()


def fetch_eastmoney_us_daily(
    ticker: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """从东财美股日线接口拉取数据，自动补全市场前缀 (105 纳斯达克 / 106 纽交所 / 107 美交所)。"""
    import akshare as ak

    sym = str(ticker or "").strip()
    start_fmt = start_date.replace("-", "") if start_date else "19700101"
    end_fmt = end_date.replace("-", "") if end_date else "20991231"
    em_adjust = "" if adjust == "none" else adjust

    if "." in sym:
        try:
            df = ak.stock_us_hist_em(
                symbol=sym,
                period="daily",
                start_date=start_fmt,
                end_date=end_fmt,
                adjust=em_adjust,
            )
        except (TypeError, KeyError) as exc:
            raise EmptySourceError(f"eastmoney 未找到美股代码 {ticker}") from exc
        if df is None or df.empty:
            raise EmptySourceError(f"eastmoney 未找到美股代码 {ticker}")
        return df

    upper = sym.upper()
    for mkt in ("105", "106", "107"):
        try:
            df = ak.stock_us_hist_em(
                symbol=f"{mkt}.{upper}",
                period="daily",
                start_date=start_fmt,
                end_date=end_fmt,
                adjust=em_adjust,
            )
        except (TypeError, KeyError):
            continue
        if df is not None and not df.empty:
            return df
    raise EmptySourceError(f"eastmoney 未找到美股代码 {ticker}")
