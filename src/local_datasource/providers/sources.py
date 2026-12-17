"""轻量 HTTP 与懒加载 Baostock 数据源适配器。"""
from __future__ import annotations

import io

import pandas as pd
import requests

from local_datasource.config import load_config
from local_datasource.providers.common import (
    CnDailyExpectedPlan,
    cn_now,
    filter_by_date,
    guard_cn_daily_coverage,
    is_cn_trading_day,
)
from local_datasource.providers.router import EmptySourceError
from local_datasource.providers.schema import SchemaDriftError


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


def _is_tencent_market_trading_day(symbol: str, d: pd.Timestamp) -> bool:
    """按标的市场选用交易日历：A 股在已核实年份套用休市表，港/美股只判断工作日。"""
    sym = symbol.lower()
    if sym.startswith(("sh", "sz", "bj")):
        if d.year in (2025, 2026):
            return is_cn_trading_day(d)
        return d.weekday() < 5
    return d.weekday() < 5


def _fetch_tencent_daily_segment(
    symbol: str,
    start_str: str,
    end_str: str,
    adj_param: str,
    cols: list[str],
) -> tuple[pd.DataFrame, bool]:
    """拉取腾讯日线单个窗口，返回 (DataFrame, 是否有有效行)。"""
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
    expected_key = f"{adj_param}day" if adj_param else "day"
    other_keys = [k for k in ("day", "qfqday", "hfqday") if k != expected_key]
    rows = symbol_data.get(expected_key) or []

    if not rows:
        if any(symbol_data.get(k) for k in other_keys):
            raise EmptySourceError(f"tencent 缺少 {expected_key} 数据(仅返回其他价格键)")
        return pd.DataFrame(columns=cols), False

    if len(rows) >= 640:
        raise EmptySourceError(f"tencent 单段返回 {len(rows)} 条(>= 640 上限)，疑似被截断")

    parsed = [row[:6] for row in rows if isinstance(row, (list, tuple)) and len(row) >= 6]
    if not parsed:
        return pd.DataFrame(columns=cols), False

    df = pd.DataFrame(parsed, columns=cols)
    df = _to_numeric(df, ["open", "close", "high", "low", "volume"])
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")

    df = df.drop_duplicates(subset=cols)
    if df["date"].duplicated().any():
        raise SchemaDriftError(f"tencent 单页 {start_str}~{end_str} 存在同日价格冲突")

    if start_str:
        df = df[df["date"] >= start_str[:10]]
    if end_str:
        df = df[df["date"] <= end_str[:10]]
    df = df.reset_index(drop=True)
    if df.empty:
        return pd.DataFrame(columns=cols), False
    return df, True


def fetch_tencent_http_daily(
    symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
    listing_date: str | None = None,
    suspended_days: set[str] | frozenset[str] | None = None,
    verified_trading_days: set[str] | frozenset[str] | None = None,
    expected_plan: CnDailyExpectedPlan | None = None,
) -> pd.DataFrame:
    """从腾讯财经 HTTP 接口拉取日线数据。"""
    cols = ["date", "open", "close", "high", "low", "volume"]
    adj = (adjust or "none").lower()
    adj_param = adj if adj in ("qfq", "hfq") else ""

    today = cn_now().strftime("%Y-%m-%d")
    effective_start = (
        max(start_date[:10], listing_date[:10])
        if (start_date and listing_date)
        else (listing_date[:10] if listing_date else (start_date[:10] if start_date else None))
    )
    effective_end = min(end_date[:10], today) if end_date else None
    if effective_start and effective_end and effective_start > effective_end:
        raise EmptySourceError(f"tencent 有效区间为空({effective_start}~{effective_end})")

    is_multipage = bool(start_date and end_date and int(end_date[:4]) - int(start_date[:4]) >= 2)
    if is_multipage:
        start_year = int(start_date[:4])
        end_year = int(end_date[:4])
        frames: list[pd.DataFrame] = []
        for year in range(start_year, end_year + 1, 2):
            seg_start = max(start_date[:10], f"{year}-01-01")
            seg_end = min(end_date[:10], f"{year + 1}-12-31")
            req_start = max(seg_start, effective_start) if effective_start else seg_start
            req_end = min(seg_end, effective_end) if effective_end else seg_end
            if req_start > req_end:
                continue
            seg_df, has_rows = _fetch_tencent_daily_segment(
                symbol, req_start, req_end, adj_param, cols
            )
            if has_rows:
                frames.append(seg_df)
            else:
                has_trading_day = any(
                    _is_tencent_market_trading_day(symbol, d)
                    for d in pd.date_range(req_start, req_end, freq="D")
                )
                if has_trading_day:
                    raise EmptySourceError(f"tencent 分段 {req_start}~{req_end} 在有效窗口内无数据")

        if not frames:
            if adj_param:
                raise EmptySourceError(f"tencent 缺少 {adj_param}day 复权数据")
            return pd.DataFrame(columns=cols)

        df = pd.concat(frames, ignore_index=True)
        df = df.drop_duplicates(subset=cols)
        if df["date"].duplicated().any():
            raise SchemaDriftError("tencent 跨页合并存在同日价格冲突")
        df = df.sort_values("date").reset_index(drop=True)
    else:
        df, has_rows = _fetch_tencent_daily_segment(
            symbol, effective_start or "", effective_end or "", adj_param, cols
        )
        if not has_rows:
            if adj_param:
                raise EmptySourceError(f"tencent 缺少 {adj_param}day 复权数据")
            if effective_start and effective_end:
                has_trading_day = any(
                    _is_tencent_market_trading_day(symbol, d)
                    for d in pd.date_range(effective_start, effective_end, freq="D")
                )
                if has_trading_day:
                    raise EmptySourceError(f"tencent 区间 {effective_start}~{effective_end} 在有效窗口内无数据")
            return pd.DataFrame(columns=cols)

    if effective_start or effective_end:
        df = filter_by_date(df, start_date=effective_start, end_date=effective_end, date_col="date")
    df = df.reset_index(drop=True)
    if symbol.lower().startswith(("sh", "sz")):
        df = guard_cn_daily_coverage(
            df,
            start_date=effective_start,
            end_date=effective_end,
            source="tencent",
            listing_date=listing_date,
            suspended_days=suspended_days,
            verified_trading_days=verified_trading_days,
            expected_plan=expected_plan,
        )
    return df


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
            if isinstance(exc, TypeError) and (
                "'NoneType' object is not subscriptable" in str(exc)
                or "nonetype" in str(exc).lower()
            ):
                raise EmptySourceError(f"eastmoney 未找到美股代码 {ticker}") from exc
            raise SchemaDriftError(f"eastmoney 美股响应格式异常: {exc}") from exc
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
        except (TypeError, KeyError) as exc:
            if isinstance(exc, TypeError) and (
                "'NoneType' object is not subscriptable" in str(exc)
                or "nonetype" in str(exc).lower()
            ):
                continue
            raise SchemaDriftError(f"eastmoney 美股响应格式异常: {exc}") from exc
        if df is not None and not df.empty:
            return df
    raise EmptySourceError(f"eastmoney 未找到美股代码 {ticker}")
