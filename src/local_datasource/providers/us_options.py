"""美股期权 provider：到期日清单与单到期日期权链（yfinance，免 key）。

- expiries：``yf.Ticker(symbol).options`` 到期日列表，输出 symbol,expiry
- chain：``yf.Ticker(symbol).option_chain(expiry)`` 的 calls/puts，
  按 option_type 筛选后附加 option_type/expiry 列并合并，输出完整期权链
  （行权价/买卖价/隐含波动率/成交量/持仓量等由 yfinance 原样给出）
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

import pandas as pd
import yfinance as yf

from local_datasource.formatters import format_csv_output


UsOptionsKind = Literal["expiries", "chain"]
OptionType = Literal["all", "call", "put"]

_VALID_KINDS = ("expiries", "chain")
_VALID_OPTION_TYPES = ("all", "call", "put")


def _normalize_symbol(symbol: str) -> str:
    """美股标的代码归一：去空白转大写，空值报错。"""
    sym = str(symbol or "").strip().upper()
    if not sym:
        raise ValueError("symbol 必填（美股代码，如 AAPL / SPY）")
    return sym


def _normalize_expiry(expiry: str) -> str:
    """到期日格式与合法性校验（``YYYY-MM-DD``），非法日期报错。"""
    text = str(expiry).strip()
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as e:
        raise ValueError(f"expiry 需为 YYYY-MM-DD 格式的有效日期: {expiry}") from e
    return text


def _query_expiries(symbol: str) -> pd.DataFrame:
    """到期日清单：yfinance ``.options``，空列表报错。"""
    expiries = list(yf.Ticker(symbol).options or [])
    if not expiries:
        raise ValueError(f"No options expiries for {symbol}（该标的可能无期权或 Yahoo 无数据）")
    return pd.DataFrame({"symbol": symbol, "expiry": expiries})


def _query_chain(symbol: str, expiry: str, option_type: OptionType) -> pd.DataFrame:
    """单到期日期权链：calls/puts 按 option_type 筛选后附加类型与到期日合并。

    ``chain.calls``/``chain.puts`` 可能为 None：仅纳入非 None 且非空的一侧；
    option_type=all 时单侧有数据即返回该侧，两侧都空/None 才报错。
    """
    chain = yf.Ticker(symbol).option_chain(expiry)
    frames: list[pd.DataFrame] = []
    for part, label in ((chain.calls, "call"), (chain.puts, "put")):
        if option_type not in ("all", label):
            continue
        if part is None or part.empty:
            continue
        part = part.copy()
        part["option_type"] = label
        frames.append(part)
    if not frames:
        raise ValueError(f"No option chain for {symbol} expiry={expiry}（option_type={option_type}）")
    df = pd.concat(frames, ignore_index=True)
    df["expiry"] = expiry
    return df


def query_us_options(
    symbol: str,
    kind: UsOptionsKind,
    file_path: str,
    expiry: str | None = None,
    option_type: OptionType = "all",
) -> tuple[str, str]:
    """查询美股期权并输出 CSV。

    参数:
        symbol: 美股标的代码（如 AAPL/SPY）
        kind: ``expiries``（到期日清单）/ ``chain``（单到期日期权链）
        file_path: 输出 CSV 路径
        expiry: 到期日 ``YYYY-MM-DD``，kind=chain 必填（先用 kind=expiries 查）
        option_type: chain 的类型筛选 ``all`` / ``call`` / ``put``
    """
    sym = _normalize_symbol(symbol)
    if kind not in _VALID_KINDS:
        raise ValueError(f"Unsupported kind: {kind}, use one of {list(_VALID_KINDS)}")
    if option_type not in _VALID_OPTION_TYPES:
        raise ValueError(f"Unsupported option_type: {option_type}, use one of {list(_VALID_OPTION_TYPES)}")

    if kind == "expiries":
        df = _query_expiries(sym)
    else:
        if not expiry:
            raise ValueError("kind=chain 需要 expiry（到期日，可先用 kind=expiries 查清单）")
        df = _query_chain(sym, _normalize_expiry(expiry), option_type)

    return format_csv_output(df, file_path)
