"""外汇 provider:人民币中间价 + 中行牌价 + 离岸 USDCNH + 交叉盘。

- mid:央行中间价 ``fx_central_parity_safe`` 全表(1994-01-01 起,25 币种),
  值保持"100 外币 = X 人民币"官方口径原样不换算;``currency`` 传逗号分隔
  币种代码(如 ``usd,eur``)时只输出指定列
- bochina:新浪中行人民币牌价 ``fx_boc_rate_sina``,数据约 2012 年起,
  长区间分页拉取较慢;``symbol`` 为币种中文名(如 ``美元``/``港币``),
  起止日期必填(akshare 缺省值是任取的示例区间,静默透传会拿到错数据)
- usdcnh / cross:Yahoo Finance 日线收盘价(``USDCNH=X`` / ``<PAIR>=X``);
  yfinance 的 end 为排他区间 → 补一天再由闭区间过滤截齐;
  Yahoo 不可达时报含"不可达"的网络指引
"""
from __future__ import annotations

import re
from typing import Literal

import akshare as ak
import pandas as pd

from local_datasource.formatters import format_csv_output
from local_datasource.providers.ak_compat import call_ak
from local_datasource.providers.common import (
    EmptySourceError,
    check_kind_params,
    fetch_yahoo_daily,
    filter_by_date,
    require_columns,
    to_compact_date,
)
from local_datasource.providers.router import SourceCandidate, get_router
from local_datasource.providers.schema import map_direct, to_stooq_symbol
from local_datasource.providers.sources import fetch_sina_fx_daily, fetch_stooq_daily


FxKind = Literal["mid", "bochina", "usdcnh", "cross"]

# mid:央行中间价中文币种列 → 小写 ISO 代码(值保持"100 外币"口径原样)
_BOC_SAFE_COLUMNS = {
    "美元": "usd", "欧元": "eur", "日元": "jpy", "港元": "hkd", "英镑": "gbp",
    "澳元": "aud", "新西兰元": "nzd", "新加坡元": "sgd", "瑞士法郎": "chf",
    "加元": "cad", "澳门元": "mop", "林吉特": "myr", "卢布": "rub", "兰特": "zar",
    "韩元": "krw", "迪拉姆": "aed", "里亚尔": "sar", "福林": "huf", "兹罗提": "pln",
    "丹麦克朗": "dkk", "瑞典克朗": "sek", "挪威克朗": "nok", "里拉": "try",
    "比索": "mxn", "泰铢": "thb",
}

# bochina:新浪中行牌价中文列 → 输出列(注意新浪侧币种叫"港币"非"港元")
_BOC_SINA_COLUMNS = {
    "日期": "date",
    "中行汇买价": "buy",
    "中行钞买价": "cash_buy",
    "中行钞卖价/汇卖价": "sell",
    "央行中间价": "mid",
    "中行折算价": "boc_ref",
}

_USDCNH_TICKER = "USDCNH=X"

_MID_UNIT_LINE = "单位：100 外币 = X 人民币（官方中间价口径）"


def _select_mid_currencies(currency: str | None) -> list[str]:
    """解析 mid 的 ``currency`` 过滤(如 ``usd,eur``,逗号/空格分隔,大小写不敏感)。

    返回中文列名列表(保持用户书写顺序,去重);缺省返回全部 25 币种;
    未知代码报可读错误并列出有效代码。
    """
    if not currency or not currency.strip():
        return list(_BOC_SAFE_COLUMNS)
    code_to_cn = {code: cn for cn, code in _BOC_SAFE_COLUMNS.items()}
    codes: list[str] = []
    for token in re.split(r"[,\s;，、]+", currency.strip()):
        code = token.strip().lower()
        if not code:
            continue
        if code not in code_to_cn:
            raise ValueError(
                f"未知币种代码: {token}(有效代码: {', '.join(code_to_cn)};示例: usd,eur)"
            )
        if code not in codes:
            codes.append(code)
    return [code_to_cn[c] for c in codes] if codes else list(_BOC_SAFE_COLUMNS)


def _query_mid(currency: str | None, start_date: str | None, end_date: str | None) -> pd.DataFrame:
    """央行中间价全表:输出 date + 币种小写列,值保持"100 外币"口径原样(不 dropna,
    早期年份多数币种本就无牌价)。"""
    df = call_ak(ak, "fx_central_parity_safe", "currency_boc_safe")
    if df is None or df.empty:
        raise ValueError("央行中间价(fx_central_parity_safe)返回空数据")
    require_columns(df, ["日期"], "央行中间价 fx_central_parity_safe")
    unknown = [c for c in df.columns if c != "日期" and c not in _BOC_SAFE_COLUMNS]
    if unknown:
        raise ValueError(
            f"fx_central_parity_safe 出现未映射币种列 {unknown},请检查 akshare 版本并在 fx.py 补充映射"
        )
    keep_cn = _select_mid_currencies(currency)
    require_columns(df, keep_cn, "央行中间价 fx_central_parity_safe")
    df = df.rename(columns={"日期": "date", **_BOC_SAFE_COLUMNS})
    keep = ["date"] + [_BOC_SAFE_COLUMNS[c] for c in keep_cn]
    df = filter_by_date(df[keep], start_date, end_date)
    if df.empty:
        raise ValueError(f"mid 在 {start_date or '最早'}~{end_date or '最新'} 区间无数据")
    return df.sort_values("date").reset_index(drop=True)


def _query_bochina(symbol: str | None, start_date: str | None, end_date: str | None) -> pd.DataFrame:
    """中行人民币牌价:输出 date/buy/cash_buy/sell/mid/boc_ref(约 2012 年起,长区间慢)。"""
    if not symbol or not symbol.strip():
        raise ValueError(
            "kind=bochina 需提供 symbol(币种中文名,如 '美元';注意新浪侧是 '港币' 不是 '港元')"
        )
    if not start_date or not end_date:
        raise ValueError(
            "kind=bochina 需提供 start_date 与 end_date(YYYY-MM-DD;"
            "akshare 缺省值是任取的示例区间,静默透传会拿到错数据)"
        )
    df = call_ak(
        ak,
        "fx_boc_rate_sina",
        "currency_boc_sina",
        symbol=symbol.strip(),
        start_date=to_compact_date(start_date, default_today=False),
        end_date=to_compact_date(end_date, default_today=False),
    )
    if df is None or df.empty:
        raise ValueError(
            f"中行牌价(fx_boc_rate_sina, symbol={symbol})在 {start_date}~{end_date} 返回空数据"
            f"(数据约 2012 年起;币种中文名如 '美元'/'港币')"
        )
    require_columns(df, list(_BOC_SINA_COLUMNS), "新浪 fx_boc_rate_sina")
    df = filter_by_date(df.rename(columns=_BOC_SINA_COLUMNS), start_date, end_date)
    if df.empty:
        raise ValueError(f"中行牌价 symbol={symbol} 在 {start_date}~{end_date} 区间无数据")
    return df.sort_values("date").reset_index(drop=True)


def _query_yahoo_close(ticker: str, start_date: str | None, end_date: str | None) -> pd.DataFrame:
    """Yahoo Finance 日线收盘价:输出 date/close(共享 helper 处理 end 排他与网络报错)。"""
    return fetch_yahoo_daily(ticker, start_date, end_date, ["date", "close"])


def _finalize_close_series(
    df: pd.DataFrame, label: str, start_date: str | None, end_date: str | None
) -> pd.DataFrame:
    """收盘价序列收尾:区间过滤 → 丢弃 close 缺失行 → 空表报错 → 仅保留 date/close 升序(usdcnh/cross 共用)。"""
    df = filter_by_date(df, start_date, end_date)
    df = df.dropna(subset=["close"])  # 与 global_rates 一致:输出不残留 close 缺失行
    if df.empty:
        raise ValueError(f"{label} 在 {start_date or '最早'}~{end_date or '最新'} 区间无数据")
    return df[["date", "close"]].sort_values("date").reset_index(drop=True)


def _fetch_em_fx(pair_code: str, start_date: str | None, end_date: str | None) -> pd.DataFrame:
    try:
        raw = ak.fx_hist_em(symbol=pair_code)
    except KeyError as exc:
        raise EmptySourceError(f"eastmoney fx_hist_em 不支持币种对 {pair_code}") from exc
    if raw is None or raw.empty:
        raise EmptySourceError(f"eastmoney fx_hist_em({pair_code})返回空数据")
    return map_direct(
        raw,
        "fx_daily",
        rename={"日期": "date", "最新价": "close", "今开": "open", "最高": "high", "最低": "low"},
        start_date=start_date,
        end_date=end_date,
    )


def _fetch_fx_close_routed(
    dataset: str,
    ticker: str,
    label: str,
    start_date: str | None,
    end_date: str | None,
) -> tuple[pd.DataFrame, str]:
    pair_code = re.sub(r"=X$", "", ticker.upper())
    stooq_sym = to_stooq_symbol(ticker, "fx")
    candidates = [
        SourceCandidate(
            vendor="yahoo",
            region="overseas",
            fetcher=lambda: _query_yahoo_close(ticker, start_date, end_date),
        ),
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: map_direct(
                fetch_sina_fx_daily(pair_code, start_date, end_date),
                "fx_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=lambda: _fetch_em_fx(pair_code, start_date, end_date),
        ),
        SourceCandidate(
            vendor="stooq",
            region="overseas",
            fetcher=lambda: map_direct(
                fetch_stooq_daily(stooq_sym, start_date, end_date),
                "fx_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
    ]
    try:
        res = get_router().fetch(dataset, candidates)
    except ValueError as e:
        raise ValueError(
            f"{e}。该源在当前网络不可达,请检查网络/代理后重试"
        ) from (e.__cause__ or e)
    df = _finalize_close_series(res.df, label, start_date, end_date)
    return df, res.format_label()


def _query_usdcnh(start_date: str | None, end_date: str | None) -> tuple[pd.DataFrame, str]:
    """离岸人民币 USDCNH=X 日线:输出 date/close 升序。"""
    return _fetch_fx_close_routed("fx_usdcnh", _USDCNH_TICKER, "usdcnh", start_date, end_date)


def _normalize_pair(pair: str) -> str:
    """货币对归一:``EUR/USD`` / ``eur-usd`` / ``eurusd`` → ``EURUSD``(大写无分隔)。"""
    s = re.sub(r"[\s/\-_:]", "", str(pair)).upper()
    if not re.fullmatch(r"[A-Z]{6}", s):
        raise ValueError(f"Unrecognized pair: {pair}(示例: EUR/USD 或 EURUSD,两个 ISO 货币代码)")
    return s


def _query_cross(pair: str | None, start_date: str | None, end_date: str | None) -> tuple[pd.DataFrame, str]:
    """交叉盘 ``<PAIR>=X`` 日线:pair 归一为大写无分隔,输出 date/close 升序。"""
    if not pair or not str(pair).strip():
        raise ValueError("kind=cross 需提供 pair(如 'EUR/USD' 或 'EURUSD')")
    ticker = f"{_normalize_pair(pair)}=X"
    return _fetch_fx_close_routed("fx_cross", ticker, f"cross {ticker}", start_date, end_date)


def query_fx(
    kind: FxKind,
    file_path: str,
    currency: str | None = None,
    symbol: str | None = None,
    pair: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[str, str]:
    """查询外汇数据(人民币中间价/中行牌价/离岸人民币/交叉盘)并输出 CSV。

    参数:
        kind: ``mid`` / ``bochina`` / ``usdcnh`` / ``cross``
        currency: 仅 mid,逗号分隔币种代码(如 ``usd,eur``),缺省输出全部 25 币种
        symbol: 仅 bochina,币种中文名(如 ``美元``;注意 ``港币``)
        pair: 仅 cross,货币对(如 ``EUR/USD`` 或 ``EURUSD``)
        start_date/end_date: ``YYYY-MM-DD``(bochina 必填;mid/usdcnh/cross 可选)
    """
    if kind not in ("mid", "bochina", "usdcnh", "cross"):
        raise ValueError(f"Unsupported fx kind: {kind}, use 'mid', 'bochina', 'usdcnh' or 'cross'")
    check_kind_params(
        kind,
        ("currency", currency, "mid"),
        ("symbol", symbol, "bochina"),
        ("pair", pair, "cross"),
    )
    source_label: str | None = None
    if kind == "mid":
        df = _query_mid(currency, start_date, end_date)
    elif kind == "bochina":
        df = _query_bochina(symbol, start_date, end_date)
    elif kind == "usdcnh":
        df, source_label = _query_usdcnh(start_date, end_date)
    else:
        df, source_label = _query_cross(pair, start_date, end_date)

    if df.empty:
        raise ValueError(f"No data returned for fx kind={kind}")
    file_path, summary = format_csv_output(df, file_path, source_label=source_label)
    if kind == "mid":
        # mid 的数值是"100 外币"口径,summary 显式注明单位防止误读为 1 外币
        summary = f"{_MID_UNIT_LINE}\n{summary}"
    return file_path, summary
