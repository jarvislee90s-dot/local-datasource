"""国内期货 provider:单合约/主连行情 + 合约清单。

- hist·daily:单合约/主连全历史(新浪,自上市含持仓量);主连自品种上市日
  (或 2005-01-04,取较早)起,共 83 个主连品种,IF0 特例仅自 2017-01-17;
  两种路径输出同一组 8 列 date..settle
- hist·min:新浪源,约 4 个交易日,超覆盖按守卫报错
- contracts:交易所官方挂牌表(CFFEX/CZCE/SHFE/INE/DCE/GFEX),按品种前缀过滤

按需拉取,统一输出 CSV。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

import akshare as ak
import pandas as pd
import requests

from local_datasource.config import load_config
from local_datasource.formatters import format_csv_output
from local_datasource.providers.ak_compat import call_ak
from local_datasource.providers.common import (
    filter_by_date,
    filter_by_datetime,
    guard_minute_depth,
    require_columns,
    require_minute_range,
    to_compact_date,
    validate_period,
)
from local_datasource.providers.router import BusinessInputError, SourceCandidate, get_router
from local_datasource.providers.schema import guard_preflight_minute_span, map_direct


FuturesKind = Literal["hist", "contracts", "positions"]
FuturesPeriod = Literal["daily", "min"]

_CFFEX_POS_VARIETIES = {"T", "TL", "TF", "TS", "IF", "IH", "IC", "IM"}
_CFFEX_POS_MAX_DAYS = 90
_CFFEX_POS_URL = "http://www.cffex.com.cn/sj/ccpm/{ym}/{day}/{var}_1.csv"

# 主连日线:新浪中文列 → 与单合约一致的 8 列契约(顺序固定,作为消费方读列依据)
_MAIN_DAILY_COLUMNS = {
    "日期": "date", "开盘价": "open", "最高价": "high", "最低价": "low",
    "收盘价": "close", "成交量": "volume", "持仓量": "hold", "动态结算价": "settle",
}

# 品种前缀 → 交易所(kind=contracts 路由)。未收录品种报错提示补充映射。
_VARIETY_EXCHANGE: dict[str, list[str]] = {
    "CFFEX": ["IF", "IH", "IC", "IM", "TS", "TF", "T", "TL", "IO", "HO", "MO"],
    "SHFE": ["CU", "AL", "ZN", "PB", "NI", "SN", "AU", "AG", "RB", "WR", "FU", "BU",
             "RU", "SP", "SS", "AO", "BC", "LU", "BR", "HC"],
    "DCE": ["A", "B", "M", "Y", "P", "C", "CS", "JD", "L", "V", "PP", "J", "JM", "I",
            "EG", "EB", "PG", "RR", "LH"],
    "CZCE": ["WH", "PM", "RI", "RS", "JR", "LR", "OI", "RM", "CF", "CY", "SR", "TA",
             "MA", "FG", "SA", "UR", "PF", "SH", "PX",
             "AP", "CJ", "PK", "PL", "PR", "SF", "SM", "ZC"],
    "INE": ["SC", "NR", "EC"],
    "GFEX": ["SI", "LC", "PS"],
}

_CONTRACT_INFO_APIS: dict[str, callable] = {
    "CFFEX": lambda d: ak.futures_contract_info_cffex(date=d),
    "CZCE": lambda d: ak.futures_contract_info_czce(date=d),
    "SHFE": lambda d: ak.futures_contract_info_shfe(date=d),
    "INE": lambda d: ak.futures_contract_info_ine(date=d),
    "DCE": lambda d: ak.futures_contract_info_dce(),
    "GFEX": lambda d: ak.futures_contract_info_gfex(),
}


def _normalize_futures_code(symbol: str) -> str:
    """合约/主连代码归一:大写、去空格与连字符;``IM主连``/``im0`` → ``IM0``。"""
    s = re.sub(r"[\s\-]", "", str(symbol)).upper()
    m = re.fullmatch(r"([A-Z]{1,2})(主连|0)", s)
    if m:
        return m.group(1) + "0"
    if re.fullmatch(r"[A-Z]{1,2}\d{3,4}", s):
        return s
    if re.fullmatch(r"[A-Z]{1,2}", s):
        raise ValueError(
            f"Unrecognized futures code: {symbol}"
            f"(品种代码请配 kind=contracts 查挂牌合约;行情请给合约如 IM2612 或主连 IM0)"
        )
    raise ValueError(f"Unrecognized futures code: {symbol}(示例: IM2612 / IM0)")


def _exchange_of_variety(variety: str) -> str:
    for exch, varieties in _VARIETY_EXCHANGE.items():
        if variety.upper() in varieties:
            return exch
    raise ValueError(f"未识别品种: {variety}。已支持品种见 provider 映射表,可在 issue 中补充")


def _query_hist_daily(
    code: str,
    start_date: str | None,
    end_date: str | None,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[pd.DataFrame, str, str | None]:
    """日线:``IM0`` 走主连接口(全历史,自品种上市日或 2005-01-04 取较早),
    其余走新浪单合约接口;两条路径输出同一组 8 列 date..settle(列名归一契约)。"""
    if re.fullmatch(r"[A-Z]{1,2}0", code):
        def _fetch_main() -> pd.DataFrame:
            df = ak.futures_main_sina(
                symbol=code,
                start_date=to_compact_date(start_date) if start_date else "19900101",
                end_date=to_compact_date(end_date) if end_date else datetime.now().strftime("%Y%m%d"),
            )
            if df.empty:
                raise ValueError(f"No daily data for futures {code}")
            require_columns(df, list(_MAIN_DAILY_COLUMNS), "新浪 futures_main_sina")
            df = df.rename(columns=_MAIN_DAILY_COLUMNS)[list(_MAIN_DAILY_COLUMNS.values())]
            return filter_by_date(df, start_date, end_date, date_col="date")

        candidates = [SourceCandidate(vendor="sina", region="cn", fetcher=_fetch_main)]
        res = get_router().fetch("futures_daily", candidates, allow_partial=allow_partial, source=source)
        return res.df, res.format_label(), res.warning

    candidates = [
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: map_direct(
                ak.futures_zh_daily_sina(symbol=code),
                "futures_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
    ]
    res = get_router().fetch("futures_daily", candidates, allow_partial=allow_partial, source=source)
    return res.df, res.format_label(), res.warning


def _query_hist_minute(
    code: str,
    freq: str,
    start_date: str,
    end_date: str,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[pd.DataFrame, str, str | None]:
    """分钟:先执行高频前置护栏,再走新浪源(双版本兼容),超覆盖支持 allow_partial。"""
    guard_preflight_minute_span(freq, start_date, end_date, source=source)

    def _fetch_sina() -> pd.DataFrame:
        df = call_ak(ak, "futures_zh_min_sina", "futures_zh_minute_sina", symbol=code, period=freq)
        guard_minute_depth(df, start_date, source="新浪", end_date=end_date)
        filtered = filter_by_datetime(df, start_date, end_date)
        if filtered.empty:
            raise ValueError(f"No minute data for futures {code} between {start_date} and {end_date}")
        return filtered

    candidates = [SourceCandidate(vendor="sina", region="cn", fetcher=_fetch_sina)]
    res = get_router().fetch("futures_min", candidates, allow_partial=allow_partial, source=source)
    return res.df, res.format_label(), res.warning


def _parse_cffex_positions_csv(raw_bytes: bytes, variety: str, fallback_date: str) -> pd.DataFrame:
    text = raw_bytes.decode("gbk", errors="replace")
    if not text.strip() or "<html" in text[:200].lower():
        return pd.DataFrame()
    rows: list[dict] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("交易日") or line.startswith(","):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 12:
            continue
        trade_day_raw, contract, rank_raw = parts[0], parts[1], parts[2]
        if not rank_raw.isdigit():
            continue
        day_str = (
            f"{trade_day_raw[:4]}-{trade_day_raw[4:6]}-{trade_day_raw[6:8]}"
            if len(trade_day_raw) == 8 and trade_day_raw.isdigit()
            else fallback_date
        )
        rows.append({
            "date": day_str,
            "symbol": contract,
            "variety": variety,
            "rank": int(rank_raw),
            "vol_member": parts[3],
            "vol": pd.to_numeric(parts[4], errors="coerce"),
            "vol_chg": pd.to_numeric(parts[5], errors="coerce"),
            "long_member": parts[6],
            "long_oi": pd.to_numeric(parts[7], errors="coerce"),
            "long_chg": pd.to_numeric(parts[8], errors="coerce"),
            "short_member": parts[9],
            "short_oi": pd.to_numeric(parts[10], errors="coerce"),
            "short_chg": pd.to_numeric(parts[11], errors="coerce"),
        })
    return pd.DataFrame(rows)


def _query_cffex_positions(
    symbol: str,
    start_date: str | None,
    end_date: str | None,
    trade_date: str | None,
    *,
    detail: bool = False,
) -> pd.DataFrame:
    m = re.match(r"^([A-Za-z]+)", str(symbol).strip())
    if not m:
        raise ValueError(f"kind=positions 需要中金所品种代码(如 T/TL/TF/TS/IF/IH/IC/IM), got: {symbol}")
    variety = m.group(1).upper()
    if variety not in _CFFEX_POS_VARIETIES:
        raise ValueError(
            f"kind=positions 仅支持中金所品种 {sorted(_CFFEX_POS_VARIETIES)}, got: {variety}"
        )

    if bool(start_date) != bool(end_date):
        raise ValueError("start_date 与 end_date 需成对提供")
    if start_date and end_date:
        s_dt = pd.Timestamp(start_date[:10])
        e_dt = pd.Timestamp(end_date[:10])
        span = (e_dt - s_dt).days
        if span < 0:
            raise ValueError(f"start_date({start_date}) 不能晚于 end_date({end_date})")
        if span > _CFFEX_POS_MAX_DAYS:
            raise BusinessInputError(
                f"kind=positions 单次跨度 {span} 天超过上限 {_CFFEX_POS_MAX_DAYS} 天，请缩小起止区间"
            )
        days = [d.strftime("%Y-%m-%d") for d in pd.date_range(s_dt, e_dt, freq="D") if d.weekday() < 5]
    else:
        target = trade_date[:10] if trade_date else datetime.now().strftime("%Y-%m-%d")
        days = [target]

    timeout = float(load_config().routing.timeout_seconds)
    eff_timeout = timeout if timeout > 0 else 15.0
    frames: list[pd.DataFrame] = []
    headers = {"User-Agent": "Mozilla/5.0"}

    for day in days:
        compact = day.replace("-", "")
        url = _CFFEX_POS_URL.format(ym=compact[:6], day=compact[6:8], var=variety)
        resp = requests.get(url, headers=headers, timeout=eff_timeout)
        if resp.status_code == 404:
            continue
        resp.raise_for_status()
        day_df = _parse_cffex_positions_csv(resp.content, variety, day)
        if not day_df.empty:
            frames.append(day_df)

    if not frames:
        raise ValueError(f"No CFFEX position data for {variety} ({days[0]} ~ {days[-1]})")

    raw = pd.concat(frames, ignore_index=True)
    if detail:
        return raw.sort_values(["date", "symbol", "rank"]).reset_index(drop=True)

    for col in ("vol", "long_oi", "short_oi", "long_chg", "short_chg"):
        raw[col] = pd.to_numeric(raw[col], errors="coerce").fillna(0)
    agg = (
        raw.groupby(["date", "symbol", "variety"], as_index=False)
        .agg(
            vol_top20=("vol", "sum"),
            long_top20=("long_oi", "sum"),
            short_top20=("short_oi", "sum"),
            long_chg=("long_chg", "sum"),
            short_chg=("short_chg", "sum"),
        )
    )
    agg["net_long_top20"] = agg["long_top20"] - agg["short_top20"]
    agg["net_chg"] = agg["long_chg"] - agg["short_chg"]
    return agg[
        ["date", "symbol", "variety", "vol_top20", "long_top20", "short_top20",
         "net_long_top20", "long_chg", "short_chg", "net_chg"]
    ].sort_values(["date", "symbol"]).reset_index(drop=True)


def fetch_contracts(variety: str, trade_date: str | None) -> pd.DataFrame:
    """交易所官方挂牌表按品种前缀过滤;期权 provider(IO/HO/MO)复用同一实现。

    列名随 akshare 版本可能有差异,做候选列匹配。
    """
    exch = _exchange_of_variety(variety)
    df = _CONTRACT_INFO_APIS[exch](to_compact_date(trade_date))
    code_col = next((c for c in ("合约代码", "代码", "symbol") if c in df.columns), None)
    if code_col is None:
        raise ValueError("该交易所合约清单列名不受支持,请检查 akshare 版本")
    out = df[df[code_col].astype(str).str.upper().str.match(rf"^{re.escape(variety.upper())}\d")].copy()
    if out.empty:
        raise ValueError(f"No contracts matched variety: {variety}")
    return out


def query_futures(
    symbol: str,
    file_path: str,
    kind: FuturesKind = "hist",
    period: FuturesPeriod = "daily",
    freq: str = "1",
    start_date: str | None = None,
    end_date: str | None = None,
    trade_date: str | None = None,
    source: str = "auto",
    allow_partial: bool | None = None,
    detail: bool = False,
) -> tuple[str, str]:
    """查询国内期货并输出 CSV。

    参数:
        symbol: 合约(IM2612)/主连(IM0)/品种(IM, kind=contracts/positions)
        kind: ``hist`` 默认 / ``contracts`` / ``positions``(中金所前 20 机构持仓与净多空)
        period: ``daily`` 默认 / ``min``(需 start_date+end_date)
        freq: 分钟粒度 1/5/15/30/60,默认 1
        start_date/end_date: ``YYYY-MM-DD``
        trade_date: contracts/positions 用,``YYYY-MM-DD``,默认今天
        source: ``auto`` 默认 / 显式源名
        allow_partial: 覆盖不足时降级返回最宽可用数据并标 Warning
        detail: kind=positions 时是否输出前 20 会员明细（默认 False 输出汇总净多空）
    """
    source_label: str | None = None
    warning: str | None = None
    if kind == "contracts":
        variety = re.match(r"^[A-Za-z]+", str(symbol).strip())
        if not variety:
            raise ValueError(f"kind=contracts 需要品种代码(如 IM/RB),got: {symbol}")
        df = fetch_contracts(variety.group(0), trade_date)
    elif kind == "positions":
        df = _query_cffex_positions(symbol, start_date, end_date, trade_date, detail=detail)
        source_label = "cffex"
    elif kind == "hist":
        validate_period(period)
        code = _normalize_futures_code(symbol)
        if period == "min":
            require_minute_range(start_date, end_date)
            df, source_label, warning = _query_hist_minute(
                code, freq, start_date, end_date, source=source, allow_partial=allow_partial
            )
        else:
            df, source_label, warning = _query_hist_daily(
                code, start_date, end_date, source=source, allow_partial=allow_partial
            )
    else:
        raise ValueError(f"Unsupported futures kind: {kind}, use 'hist', 'contracts' or 'positions'")

    if df.empty:
        raise ValueError(f"No data returned for futures kind={kind}")
    return format_csv_output(df, file_path, source_label=source_label, warning=warning)
