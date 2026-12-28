"""轻量 HTTP 与懒加载 Baostock 数据源适配器。"""
from __future__ import annotations

import io
from datetime import datetime, timedelta
from typing import Literal

import pandas as pd
import requests

from local_datasource.config import load_config
from local_datasource.providers.ak_compat import call_ak
from local_datasource.providers.baostock_worker import run_baostock_isolated
from local_datasource.providers.common import (
    _CN_VERIFIED_YEARS,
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
_SINA_FX_DAILY_URL = "https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var%20_x=/NewForexService.getDayKLine"
_FRED_EFFR_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=EFFR"
_EM_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_BAOSTOCK_MIN_CHUNK_DAYS = 180


def _to_numeric(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    for col in cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def _is_tencent_market_trading_day(symbol: str, d: pd.Timestamp) -> bool:
    """按标的市场选用交易日历：A 股在已核实年份套用休市表，港/美股只判断工作日。"""
    sym = symbol.lower()
    if sym.startswith(("sh", "sz", "bj")):
        if d.year in _CN_VERIFIED_YEARS:
            return is_cn_trading_day(d)
        return d.weekday() < 5
    return d.weekday() < 5


def _fetch_tencent_daily_segment(
    symbol: str,
    start_str: str,
    end_str: str,
    adj_param: str,
    cols: list[str],
    *,
    enforce_640_limit: bool = True,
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

    if enforce_640_limit and len(rows) >= 640:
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
    *,
    run_coverage_guard: bool = True,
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
                symbol, req_start, req_end, adj_param, cols, enforce_640_limit=True
            )
            if has_rows:
                frames.append(seg_df)
            elif frames or listing_date is not None:
                # 已开始出现行情后（或已知 listing_date 时）遇空段视为缺失；
                # 仅在 listing_date 未知时跳过前导上市前空段
                has_trading_day = any(
                    _is_tencent_market_trading_day(symbol, d)
                    for d in pd.date_range(req_start, req_end, freq="D")
                )
                if has_trading_day:
                    raise EmptySourceError(f"tencent 分段 {req_start}~{req_end} 在有效窗口内无数据")

        if not frames:
            if effective_start and effective_end:
                has_trading_day = any(
                    _is_tencent_market_trading_day(symbol, d)
                    for d in pd.date_range(effective_start, effective_end, freq="D")
                )
                if has_trading_day:
                    raise EmptySourceError(f"tencent 区间 {effective_start}~{effective_end} 在有效窗口内无数据")
            if adj_param:
                raise EmptySourceError(f"tencent 缺少 {adj_param}day 复权数据")
            raise EmptySourceError(f"tencent 区间 {effective_start}~{effective_end} 在有效窗口内无数据")

        df = pd.concat(frames, ignore_index=True)
        df = df.drop_duplicates(subset=cols)
        if df["date"].duplicated().any():
            raise SchemaDriftError("tencent 跨页合并存在同日价格冲突")
        df = df.sort_values("date").reset_index(drop=True)
    else:
        has_date_bound = bool(effective_start or effective_end)
        df, has_rows = _fetch_tencent_daily_segment(
            symbol,
            effective_start or "",
            effective_end or "",
            adj_param,
            cols,
            enforce_640_limit=has_date_bound,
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
    if run_coverage_guard and symbol.lower().startswith(("sh", "sz", "bj")):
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


def _estimate_tencent_min_count(freq: str, start_date: str | None, end_date: str | None, default_count: int) -> int:
    if not start_date or not end_date:
        return default_count
    try:
        freq_min = max(1, int(str(freq).strip().lower().strip("m")))
        span_days = max(1, (pd.Timestamp(end_date[:10]) - pd.Timestamp(start_date[:10])).days + 1)
        bars_per_day = max(1, 240 // freq_min)
        est = int(span_days * 1.2 * bars_per_day) + bars_per_day
        return max(320, min(1000, est))
    except Exception:
        return default_count


def fetch_tencent_http_min(
    symbol: str,
    freq: str = "5",
    count: int | None = None,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """从腾讯财经 HTTP 接口拉取分钟线数据。"""
    cols = ["datetime", "open", "close", "high", "low", "volume"]
    freq_num = str(freq).strip().lower().strip("m")
    key = f"m{freq_num}"
    eff_count = int(count) if count is not None else _estimate_tencent_min_count(freq_num, start_date, end_date, 640)
    param = f"{symbol},{key},,{eff_count}"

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


def fetch_sina_fx_daily(
    symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """从新浪外汇 HTTP 接口拉取日线（支持 DINIW 美元指数、USDCNH、EURUSD 等）。

    注意实测新浪字段顺序为 ``date,open,low,high,close``（第 3 列是 low，第 4 列是 high），
    函数内统一重排为规范 ``date,open,high,low,close``。
    """
    cols = ["date", "open", "high", "low", "close"]
    headers = {**_HEADERS, "Referer": "https://finance.sina.com.cn/"}
    resp = requests.get(
        _SINA_FX_DAILY_URL,
        params={"symbol": symbol},
        headers=headers,
        timeout=_request_timeout(),
    )
    resp.raise_for_status()
    text = resp.text or ""
    start_idx = text.find('("')
    end_idx = text.rfind('")')
    if start_idx == -1 or end_idx == -1 or end_idx <= start_idx + 2:
        raise EmptySourceError(f"sina fx {symbol} 返回空数据")

    payload = text[start_idx + 2 : end_idx]
    rows: list[list[str]] = []
    for item in payload.split("|"):
        parts = item.strip().split(",")
        if len(parts) >= 5 and parts[0]:
            # 新浪原始顺序: date, open, low, high, close
            rows.append([parts[0], parts[1], parts[3], parts[2], parts[4]])
    if not rows:
        return pd.DataFrame(columns=cols)

    df = pd.DataFrame(rows, columns=cols)
    df = _to_numeric(df, ["open", "high", "low", "close"])
    df = filter_by_date(df, start_date=start_date, end_date=end_date, date_col="date")
    return df.sort_values("date").reset_index(drop=True)


def fetch_fred_effr(
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """从 FRED 官方公开 CSV 拉取日频 EFFR（免 key，与纽约联储同口径）。"""
    resp = requests.get(_FRED_EFFR_CSV_URL, headers=_HEADERS, timeout=_request_timeout())
    resp.raise_for_status()
    text = resp.text or ""
    if not text.strip():
        raise EmptySourceError("FRED EFFR CSV 返回空数据")
    df = pd.read_csv(io.StringIO(text))
    if "observation_date" not in df.columns or "EFFR" not in df.columns:
        raise SchemaDriftError(f"FRED EFFR CSV 列漂移: {list(df.columns)}")
    out = df.rename(columns={"observation_date": "date", "EFFR": "effr"})[["date", "effr"]].copy()
    out["effr"] = pd.to_numeric(out["effr"], errors="coerce")
    out = out.dropna(subset=["effr"])
    out = filter_by_date(out, start_date=start_date, end_date=end_date, date_col="date")
    if out.empty:
        raise EmptySourceError(f"FRED EFFR 在 {start_date or '最早'}~{end_date or '最新'} 无数据")
    return out.sort_values("date").reset_index(drop=True)


def fetch_eastmoney_fomc_rate(
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """从东财数据中心拉取美联储目标利率决议上限（海外 EFFR 不可达时的国内兜底）。"""
    rows: list[dict] = []
    page = 1
    total_pages = 1
    while page <= total_pages and page <= 30:
        resp = requests.get(
            _EM_DATACENTER_URL,
            params={
                "reportName": "RPT_INERESTRATEDETAILS",
                "columns": "REPORT_DATE,IR_VALUE,IR_LOWER_VALUE,INDICATOR_NAME",
                "filter": '(COUNTRY="美国")',
                "pageSize": "100",
                "pageNumber": str(page),
                "sortColumns": "REPORT_DATE",
                "sortTypes": "-1",
            },
            headers=_HEADERS,
            timeout=_request_timeout(),
        )
        resp.raise_for_status()
        payload = resp.json()
        result = payload.get("result") or {}
        if not result.get("data"):
            break
        rows.extend(result["data"])
        total_pages = int(result.get("pages") or 1)
        page += 1
    if not rows:
        raise EmptySourceError("东财 FOMC 利率接口返回空数据")
    df = pd.DataFrame(rows)
    if "REPORT_DATE" not in df.columns or "IR_VALUE" not in df.columns:
        raise SchemaDriftError(f"东财 FOMC 接口列漂移: {list(df.columns)}")
    out = pd.DataFrame({
        "date": pd.to_datetime(df["REPORT_DATE"], errors="coerce").dt.strftime("%Y-%m-%d"),
        "effr": pd.to_numeric(df["IR_VALUE"], errors="coerce"),
    })
    out = out.dropna(subset=["date", "effr"]).drop_duplicates(subset=["date"])
    out = filter_by_date(out, start_date=start_date, end_date=end_date, date_col="date")
    if out.empty:
        raise EmptySourceError(f"东财 FOMC 利率在 {start_date or '最早'}~{end_date or '最新'} 无数据")
    return out.sort_values("date").reset_index(drop=True)


def _format_baostock_min_time(raw: object) -> str:
    s = str(raw).strip()
    if len(s) >= 14 and s[:14].isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}:{s[12:14]}"
    return s


def _chunk_date_range(start_date: str, end_date: str, max_days: int) -> list[tuple[str, str]]:
    start = pd.Timestamp(start_date[:10])
    end = pd.Timestamp(end_date[:10])
    chunks: list[tuple[str, str]] = []
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=max_days - 1), end)
        chunks.append((cursor.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")))
        cursor = chunk_end + timedelta(days=1)
    return chunks


def fetch_baostock_daily(
    bs_code: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """隔离进程调用 Baostock 拉取 A 股日线数据（硬超时防挂起）。"""
    fields, rows = run_baostock_isolated(
        "daily",
        {
            "bs_code": bs_code,
            "start_date": start_date or "",
            "end_date": end_date or "",
            "adjust": adjust,
        },
    )
    df = pd.DataFrame(rows, columns=fields)
    if df.empty:
        return df
    return _to_numeric(df, ["open", "high", "low", "close", "volume", "amount", "turn", "pctChg"])


def fetch_baostock_min(
    bs_code: str,
    freq: str = "5",
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "none",
) -> pd.DataFrame:
    """隔离进程调用 Baostock 拉取 A 股分钟线；跨度 >180 天自动切片合并去重。"""
    freq_str = str(freq).strip().lower().strip("m")
    if start_date and end_date:
        chunks = _chunk_date_range(start_date, end_date, _BAOSTOCK_MIN_CHUNK_DAYS)
    else:
        chunks = [(start_date or "", end_date or "")]

    frames: list[pd.DataFrame] = []
    for c_start, c_end in chunks:
        fields, rows = run_baostock_isolated(
            "min",
            {
                "bs_code": bs_code,
                "freq": freq_str,
                "start_date": c_start,
                "end_date": c_end,
                "adjust": adjust,
            },
        )
        part = pd.DataFrame(rows, columns=fields)
        if not part.empty:
            frames.append(part)

    if not frames:
        return pd.DataFrame(columns=["datetime", "open", "high", "low", "close", "volume", "amount"])

    df = pd.concat(frames, ignore_index=True)
    if "time" in df.columns:
        df = df.rename(columns={"time": "datetime"})
    if "datetime" in df.columns:
        df["datetime"] = df["datetime"].map(_format_baostock_min_time)
        df = df.drop_duplicates(subset=["datetime"], keep="first").sort_values("datetime")
    df = _to_numeric(df, ["open", "high", "low", "close", "volume", "amount"])
    return df.reset_index(drop=True)


def fetch_baostock_adjust_factor(
    bs_code: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """隔离进程调用 Baostock 拉取 A 股复权因子表。"""
    fields, rows = run_baostock_isolated(
        "adjust_factor",
        {
            "bs_code": bs_code,
            "start_date": start_date or "",
            "end_date": end_date or "",
        },
    )
    cols = ["date", "fore_adjust_factor", "back_adjust_factor", "adjust_factor"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows, columns=fields).rename(
        columns={
            "dividOperateDate": "date",
            "foreAdjustFactor": "fore_adjust_factor",
            "backAdjustFactor": "back_adjust_factor",
            "adjustFactor": "adjust_factor",
        }
    )
    keep = [c for c in cols if c in df.columns]
    df = df[keep].copy()
    df = _to_numeric(df, ["fore_adjust_factor", "back_adjust_factor", "adjust_factor"])
    if "date" in df.columns:
        df = filter_by_date(df, start_date=start_date, end_date=end_date, date_col="date")
        df = df.sort_values("date")
    return df.reset_index(drop=True)


def fetch_baostock_constituents(
    index_kind: Literal["hs300", "zz500", "sz50"],
    date: str | None = None,
) -> pd.DataFrame:
    """隔离进程调用 Baostock 拉取沪深300/中证500/上证50 历史成分股。"""
    op_map = {"hs300": "hs300_cons", "zz500": "zz500_cons", "sz50": "sz50_cons"}
    if index_kind not in op_map:
        raise ValueError(f"Unsupported index_kind: {index_kind}")
    fields, rows = run_baostock_isolated(op_map[index_kind], {"date": date or ""})
    if not rows:
        return pd.DataFrame(columns=["update_date", "code", "code_name"])
    df = pd.DataFrame(rows, columns=fields).rename(columns={"updateDate": "update_date"})
    keep = [c for c in ("update_date", "code", "code_name") if c in df.columns]
    return df[keep].reset_index(drop=True)


def fetch_baostock_industry(
    bs_code: str | None = None,
    date: str | None = None,
) -> pd.DataFrame:
    """隔离进程调用 Baostock 拉取 A 股证监会行业分类。"""
    fields, rows = run_baostock_isolated(
        "industry",
        {"bs_code": bs_code or "", "date": date or ""},
    )
    cols = ["update_date", "code", "code_name", "industry", "industry_classification"]
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows, columns=fields).rename(
        columns={
            "updateDate": "update_date",
            "industryClassification": "industry_classification",
        }
    )
    keep = [c for c in cols if c in df.columns]
    return df[keep].reset_index(drop=True)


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
            df = call_ak(
                ak,
                "stock_us_hist_em",
                "stock_us_hist",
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
            df = call_ak(
                ak,
                "stock_us_hist_em",
                "stock_us_hist",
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
