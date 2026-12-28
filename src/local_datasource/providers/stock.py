"""A 股 / 港股 / 美股行情数据 provider。

通过 SourceRouter 调度多源故障切换与统一规范 schema 映射，输出 CSV。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Literal

import akshare as ak
import pandas as pd
import requests
import yaml

from local_datasource.config import load_config
from local_datasource.formatters import format_csv_output
from local_datasource.providers.ak_compat import call_ak
from local_datasource.providers.common import (
    CnDailyExpectedPlan,
    build_cn_daily_expected_plan,
    fetch_tencent_minute,
    fetch_yahoo_daily,
    guard_cn_daily_coverage,
    guard_cn_minute_slots,
    require_minute_range,
    validate_period,
)
from local_datasource.providers.router import SourceCandidate, get_router
from local_datasource.providers.schema import (
    guard_preflight_minute_span,
    map_direct,
    map_transform,
    scale_turnover_pct_to_ratio,
    scale_volume_lots_to_shares,
    to_baostock_symbol,
    to_stooq_symbol,
    to_yahoo_symbol,
)
from local_datasource.providers.sources import (
    fetch_baostock_adjust_factor,
    fetch_baostock_daily,
    fetch_baostock_min,
    fetch_eastmoney_us_daily,
    fetch_sohu_http_daily,
    fetch_stooq_daily,
    fetch_tencent_http_daily,
    fetch_tencent_http_min,
)


Market = Literal["a", "hk", "us"]

_EM_CN_COLS: dict[str, str] = {
    "日期": "date",
    "开盘": "open",
    "最高": "high",
    "最低": "low",
    "收盘": "close",
    "成交量": "volume",
    "成交额": "amount",
    "振幅": "amplitude",
    "涨跌幅": "pct_chg",
    "涨跌额": "chg",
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


def _normalize_a_code(ticker: str) -> str:
    """将 A 股代码统一为 akshare 所需的 ``shxxxxxx`` / ``szxxxxxx`` / ``bjxxxxxx`` 格式。"""
    code = re.sub(r"\.(sh|sz|bj)$", "", ticker, flags=re.IGNORECASE)
    if code.startswith(("6", "5", "9")):
        return f"sh{code}"
    if code.startswith(("0", "1", "2", "3")):
        return f"sz{code}"
    if code.startswith(("4", "8", "43")):
        return f"bj{code}"
    return code


def _normalize_hk_code(ticker: str) -> str:
    """将港股代码去掉 ``.hk`` 后缀并补齐为 5 位数字。"""
    return re.sub(r"\.hk$", "", ticker, flags=re.IGNORECASE).zfill(5)


def _normalize_us_code(ticker: str) -> str:
    """将美股代码统一为大写。"""
    return ticker.upper()


def _a_digits(symbol: str) -> str:
    return re.sub(r"^(sh|sz|bj)", "", symbol, flags=re.IGNORECASE)


@dataclass(frozen=True)
class SecurityTradingEvidence:
    """A 股个券可信交易状态证据（上市日 + 停复牌区间 + 按日核实交易日集合）。"""

    listing_date: str | None = None
    suspended_days: frozenset[str] = frozenset()
    verified_trading_days: frozenset[str] = frozenset()
    source: str | None = None


def _parse_registry_market_map(raw_text: str) -> dict[str, dict]:
    data = yaml.safe_load(raw_text) or {}
    if not isinstance(data, dict):
        return {}
    market_map = data.get("a")
    if not isinstance(market_map, dict):
        return {}
    parsed: dict[str, dict] = {}
    for raw_sym, entry in market_map.items():
        sym = str(raw_sym).strip().lower()
        if not sym:
            continue
        if isinstance(entry, dict):
            parsed[sym] = dict(entry)
        elif isinstance(entry, str) and entry.strip():
            parsed[sym] = {"listing_date": entry.strip()[:10], "suspensions": []}
    return parsed


def load_security_status_registry() -> dict[str, dict]:
    """按优先级加载沪深 A 股个券交易状态可信证据快照。

    优先级:
      1. 环境变量 ``LOCAL_DATASOURCE_SECURITY_STATUS_FILE``
      2. ``config.yaml`` 中 ``routing.security_status_file``
      3. 包内置 ``assets/security_status.yaml``（并兼容旧 ``LOCAL_DATASOURCE_LISTING_DATES_FILE`` / ``assets/listing_dates.yaml``）
    """
    env_status_path = os.environ.get("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", "").strip()
    cfg_status_path = (load_config().routing.security_status_file or "").strip() if not env_status_path else ""

    if env_status_path:
        registry = _parse_registry_market_map(Path(env_status_path).read_text(encoding="utf-8"))
    elif cfg_status_path:
        registry = _parse_registry_market_map(Path(cfg_status_path).read_text(encoding="utf-8"))
    else:
        status_res = resources.files("local_datasource").joinpath("assets/security_status.yaml")
        if status_res.is_file():
            registry = _parse_registry_market_map(status_res.read_text(encoding="utf-8"))
        else:
            legacy_res = resources.files("local_datasource").joinpath("assets/listing_dates.yaml")
            registry = _parse_registry_market_map(legacy_res.read_text(encoding="utf-8")) if legacy_res.is_file() else {}

    legacy_env_path = os.environ.get("LOCAL_DATASOURCE_LISTING_DATES_FILE", "").strip()
    if legacy_env_path:
        legacy_map = _parse_registry_market_map(Path(legacy_env_path).read_text(encoding="utf-8"))
        for sym, entry in legacy_map.items():
            if sym not in registry:
                registry[sym] = entry
            elif not registry[sym].get("listing_date") and entry.get("listing_date"):
                registry[sym]["listing_date"] = entry["listing_date"]
    elif not env_status_path and not cfg_status_path:
        legacy_res = resources.files("local_datasource").joinpath("assets/listing_dates.yaml")
        if legacy_res.is_file():
            legacy_map = _parse_registry_market_map(legacy_res.read_text(encoding="utf-8"))
            for sym, entry in legacy_map.items():
                if sym not in registry:
                    registry[sym] = entry

    return registry


def resolve_security_trading_evidence(
    symbol: str,
    market: str = "a",
    *,
    listing_date: str | None = None,
    suspended_days: set[str] | frozenset[str] | None = None,
    verified_trading_days: set[str] | frozenset[str] | None = None,
) -> SecurityTradingEvidence:
    """按请求解析个券可信交易日证据（上市日 + 停复牌区间 + 按日核实交易日），绝不从行情反推或整股打总勾。"""
    explicit_listing = listing_date.strip()[:10] if isinstance(listing_date, str) and listing_date.strip() else None
    explicit_susp = {str(d).strip()[:10] for d in (suspended_days or ()) if str(d).strip()}
    explicit_verified = {str(d).strip()[:10] for d in (verified_trading_days or ()) if str(d).strip()}

    if market != "a":
        return SecurityTradingEvidence(
            listing_date=explicit_listing,
            suspended_days=frozenset(explicit_susp),
            verified_trading_days=frozenset(explicit_verified - explicit_susp),
            source=None,
        )

    norm = _normalize_a_code(str(symbol or "").strip().lower())
    registry = load_security_status_registry()
    entry = registry.get(norm) if norm else None

    reg_listing: str | None = None
    reg_susp: set[str] = set()
    reg_verified: set[str] = set()
    reg_source: str | None = None
    if isinstance(entry, dict):
        raw_listing = entry.get("listing_date")
        if isinstance(raw_listing, str) and raw_listing.strip():
            reg_listing = raw_listing.strip()[:10]
        raw_source = entry.get("source")
        if isinstance(raw_source, str) and raw_source.strip():
            reg_source = raw_source.strip()
        for item in entry.get("suspensions") or ():
            if not isinstance(item, dict):
                continue
            s_start = str(item.get("start") or "").strip()[:10]
            s_end = str(item.get("end") or "").strip()[:10]
            if s_start and s_end and s_start <= s_end:
                for d in pd.date_range(s_start, s_end, freq="D"):
                    reg_susp.add(d.strftime("%Y-%m-%d"))
        for raw_d in entry.get("verified_trading_days") or ():
            d_str = str(raw_d).strip()[:10]
            if d_str:
                reg_verified.add(d_str)
        for item in entry.get("verified_trading_ranges") or ():
            if not isinstance(item, dict):
                continue
            r_start = str(item.get("start") or "").strip()[:10]
            r_end = str(item.get("end") or "").strip()[:10]
            if r_start and r_end and r_start <= r_end:
                for d in pd.date_range(r_start, r_end, freq="D"):
                    reg_verified.add(d.strftime("%Y-%m-%d"))

    eff_listing = explicit_listing or reg_listing
    eff_susp = frozenset(reg_susp | explicit_susp)
    eff_verified = frozenset((reg_verified | explicit_verified) - eff_susp)
    return SecurityTradingEvidence(
        listing_date=eff_listing,
        suspended_days=eff_susp,
        verified_trading_days=eff_verified,
        source=reg_source,
    )


def resolve_trusted_listing_date(symbol: str, market: str = "a") -> str | None:
    """从可信个券交易状态元数据查询上市日期（仅支持 market='a'；未收录返回 None，绝不从行情反推）。"""
    return resolve_security_trading_evidence(symbol, market=market).listing_date


def _yahoo_candidate(
    symbol: str,
    market: str,
    start_date: str,
    end_date: str,
    adjust: str,
) -> SourceCandidate | None:
    if adjust not in ("qfq", "none"):
        return None
    yahoo_sym = to_yahoo_symbol(symbol, market)
    yahoo_note = "adj≈qfq" if adjust == "qfq" else None

    def _fetch() -> pd.DataFrame:
        raw = fetch_yahoo_daily(
            yahoo_sym,
            start_date,
            end_date,
            ["date", "open", "high", "low", "close", "volume"],
            auto_adjust=(adjust == "qfq"),
        )
        return map_direct(
            raw,
            "stock_daily",
            start_date=start_date,
            end_date=end_date,
        )

    return SourceCandidate(vendor="yahoo", region="overseas", fetcher=_fetch, note=yahoo_note)


def _stooq_candidate(
    symbol: str,
    market: str,
    start_date: str,
    end_date: str,
    adjust: str,
) -> SourceCandidate | None:
    if adjust != "qfq":
        return None
    stooq_sym = to_stooq_symbol(symbol, market)

    def _fetch() -> pd.DataFrame:
        raw = fetch_stooq_daily(stooq_sym, start_date, end_date)
        return map_direct(raw, "stock_daily", start_date=start_date, end_date=end_date)

    return SourceCandidate(vendor="stooq", region="overseas", fetcher=_fetch, note="adj≈qfq")


def _query_stock_a_min(
    ticker: str,
    start_date: str,
    end_date: str,
    file_path: str,
    freq: str,
    suspended_days: set[str] | None = None,
    *,
    source: str = "auto",
    allow_partial: bool | None = None,
) -> tuple[str, str]:
    require_minute_range(start_date, end_date)
    guard_preflight_minute_span(freq, start_date, end_date, source=source)

    symbol = _normalize_a_code(ticker)
    digits = _a_digits(symbol)
    bs_sym = to_baostock_symbol(symbol)
    freq_str = str(freq).strip().lower().strip("m")

    def _fetch_em_min() -> pd.DataFrame:
        raw = ak.stock_zh_a_hist_min_em(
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
                    suspended_days=suspended_days,
                )
        return map_transform(
            raw,
            "stock_min",
            transforms=[scale_volume_lots_to_shares],
            start_date=start_date,
            end_date=end_date,
        )

    def _fetch_tx_min() -> pd.DataFrame:
        raw = fetch_tencent_http_min(symbol, freq=freq_str, start_date=start_date, end_date=end_date)
        if raw is not None and not raw.empty and "datetime" in raw.columns:
            raw = guard_cn_minute_slots(
                raw, start_date, end_date, freq=freq,
                dt_col="datetime", source="腾讯", bar_stamp="end",
                suspended_days=suspended_days,
            )
        return map_transform(
            raw,
            "stock_min",
            transforms=[scale_volume_lots_to_shares],
            start_date=start_date,
            end_date=end_date,
        )

    def _fetch_bs_min() -> pd.DataFrame:
        raw = fetch_baostock_min(bs_sym, freq=freq_str, start_date=start_date, end_date=end_date, adjust="none")
        if raw is not None and not raw.empty and "datetime" in raw.columns:
            raw = guard_cn_minute_slots(
                raw, start_date, end_date, freq=freq,
                dt_col="datetime", source="Baostock", bar_stamp="end",
                suspended_days=suspended_days,
            )
        return map_direct(
            raw,
            "stock_min",
            start_date=start_date,
            end_date=end_date,
        )

    candidates = [
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: fetch_tencent_minute(
                symbol, freq, start_date, end_date, suspended_days=suspended_days
            ),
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
        SourceCandidate(
            vendor="baostock",
            region="cn",
            fetcher=_fetch_bs_min,
            use_timeout=False,
        ),
    ]
    res = get_router().fetch("stock_a_min", candidates, allow_partial=allow_partial, source=source)
    return format_csv_output(res.df, file_path, source_label=res.format_label(), warning=res.warning)


def _query_stock_a_daily(
    ticker: str,
    start_date: str,
    end_date: str,
    start_fmt: str,
    end_fmt: str,
    adjust: str,
    listing_date: str | None = None,
    suspended_days: set[str] | frozenset[str] | None = None,
    verified_trading_days: set[str] | frozenset[str] | None = None,
    expected_plan: CnDailyExpectedPlan | None = None,
) -> list[SourceCandidate]:
    symbol = _normalize_a_code(ticker)
    digits = _a_digits(symbol)
    bs_sym = to_baostock_symbol(symbol)
    em_adjust = "" if adjust == "none" else adjust

    tencent_candidate = SourceCandidate(
        vendor="tencent",
        region="cn",
        fetcher=lambda: map_transform(
            fetch_tencent_http_daily(
                symbol,
                start_date=start_date,
                end_date=end_date,
                adjust=adjust,
                listing_date=listing_date,
                suspended_days=suspended_days,
                verified_trading_days=verified_trading_days,
                expected_plan=expected_plan,
                run_coverage_guard=False,
            ),
            "stock_daily",
            transforms=[scale_volume_lots_to_shares],
            start_date=start_date,
            end_date=end_date,
        ),
    )

    candidates: list[SourceCandidate | None] = [
        tencent_candidate,
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: map_direct(
                call_ak(
                    ak,
                    "stock_zh_a_hist_sina",
                    "stock_zh_a_daily",
                    serialize=True,
                    symbol=symbol,
                    start_date=start_fmt,
                    end_date=end_fmt,
                    adjust=adjust,
                ),
                "stock_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=lambda: map_transform(
                call_ak(
                    ak,
                    "stock_zh_a_hist_em",
                    "stock_zh_a_hist",
                    symbol=digits,
                    period="daily",
                    start_date=start_fmt,
                    end_date=end_fmt,
                    adjust=em_adjust,
                ),
                "stock_daily",
                rename=_EM_CN_COLS,
                transforms=[scale_volume_lots_to_shares, scale_turnover_pct_to_ratio],
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        (
            SourceCandidate(
                vendor="sohu",
                region="cn",
                fetcher=lambda: map_transform(
                    fetch_sohu_http_daily(f"cn_{digits}", start_date, end_date),
                    "stock_daily",
                    transforms=[scale_volume_lots_to_shares],
                    start_date=start_date,
                    end_date=end_date,
                ),
            )
            if adjust == "none"
            else None
        ),
        _yahoo_candidate(symbol, "a", start_date, end_date, adjust),
        _stooq_candidate(symbol, "a", start_date, end_date, adjust),
        SourceCandidate(
            vendor="baostock",
            region="cn",
            fetcher=lambda: map_direct(
                fetch_baostock_daily(bs_sym, start_date, end_date, adjust=adjust),
                "stock_daily",
                start_date=start_date,
                end_date=end_date,
            ),
            use_timeout=False,
        ),
    ]
    active = [c for c in candidates if c is not None]
    if not symbol.startswith(("sh", "sz", "bj")):
        return active

    def _wrap_cn_daily_guard(cand: SourceCandidate) -> SourceCandidate:
        orig_fetcher = cand.fetcher
        vendor = cand.vendor

        def _guarded() -> pd.DataFrame:
            df = orig_fetcher()
            return guard_cn_daily_coverage(
                df,
                start_date=start_date,
                end_date=end_date,
                source=vendor,
                listing_date=listing_date,
                suspended_days=suspended_days,
                verified_trading_days=verified_trading_days,
                expected_plan=expected_plan,
            )

        return SourceCandidate(
            vendor=cand.vendor,
            region=cand.region,
            fetcher=_guarded,
            note=cand.note,
            use_timeout=cand.use_timeout,
        )

    return [_wrap_cn_daily_guard(c) for c in active]


def _query_stock_hk_daily(
    ticker: str,
    start_date: str,
    end_date: str,
    start_fmt: str,
    end_fmt: str,
    adjust: str,
    listing_date: str | None = None,
) -> list[SourceCandidate]:
    symbol = _normalize_hk_code(ticker)
    em_adjust = "" if adjust == "none" else adjust

    candidates: list[SourceCandidate | None] = [
        SourceCandidate(
            vendor="sina",
            region="cn",
            fetcher=lambda: map_direct(
                call_ak(ak, "stock_hk_hist_sina", "stock_hk_daily", symbol=symbol, adjust=em_adjust),
                "stock_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=lambda: map_transform(
                call_ak(
                    ak,
                    "stock_hk_hist_em",
                    "stock_hk_hist",
                    symbol=symbol,
                    period="daily",
                    start_date=start_fmt,
                    end_date=end_fmt,
                    adjust=em_adjust,
                ),
                "stock_daily",
                rename=_EM_CN_COLS,
                transforms=[scale_turnover_pct_to_ratio],
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="tencent",
            region="cn",
            fetcher=lambda: map_direct(
                fetch_tencent_http_daily(
                    f"hk{symbol}",
                    start_date=start_date,
                    end_date=end_date,
                    adjust=adjust,
                    listing_date=listing_date,
                ),
                "stock_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        _yahoo_candidate(symbol, "hk", start_date, end_date, adjust),
        _stooq_candidate(symbol, "hk", start_date, end_date, adjust),
    ]
    return [c for c in candidates if c is not None]


def _query_stock_us_daily(
    ticker: str,
    start_date: str,
    end_date: str,
    start_fmt: str,
    end_fmt: str,
    adjust: str,
    listing_date: str | None = None,
) -> list[SourceCandidate]:
    symbol = _normalize_us_code(ticker)
    em_adjust = "" if adjust == "none" else adjust

    candidates: list[SourceCandidate | None] = [
        (
            SourceCandidate(
                vendor="sina",
                region="cn",
                fetcher=lambda: map_direct(
                    call_ak(ak, "stock_us_hist_sina", "stock_us_daily", symbol=symbol, adjust=em_adjust),
                    "stock_daily",
                    start_date=start_date,
                    end_date=end_date,
                ),
            )
            if adjust in ("none", "qfq")
            else None
        ),
        SourceCandidate(
            vendor="eastmoney",
            region="cn",
            fetcher=lambda: map_transform(
                fetch_eastmoney_us_daily(
                    symbol,
                    start_date=start_date,
                    end_date=end_date,
                    adjust=adjust,
                ),
                "stock_daily",
                rename=_EM_CN_COLS,
                transforms=[scale_turnover_pct_to_ratio],
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        SourceCandidate(
            vendor="tencent",
            region="cn",
            fetcher=lambda: map_direct(
                fetch_tencent_http_daily(
                    f"us{symbol}",
                    start_date=start_date,
                    end_date=end_date,
                    adjust=adjust,
                    listing_date=listing_date,
                ),
                "stock_daily",
                start_date=start_date,
                end_date=end_date,
            ),
        ),
        _yahoo_candidate(symbol, "us", start_date, end_date, adjust),
        _stooq_candidate(symbol, "us", start_date, end_date, adjust),
    ]
    return [c for c in candidates if c is not None]


def _write_adjust_factor_sidecar(
    ticker: str,
    start_date: str,
    end_date: str,
    file_path: str,
    adjust_factor_file: str | None,
) -> tuple[str, int]:
    symbol = _normalize_a_code(ticker)
    bs_sym = to_baostock_symbol(symbol)
    af_df = fetch_baostock_adjust_factor(bs_sym, start_date=start_date, end_date=end_date)
    base = Path(file_path)
    af_path = adjust_factor_file or str(base.with_name(f"{base.stem}_adjust_factor.csv"))
    format_csv_output(af_df, af_path, source_label="baostock")
    return af_path, len(af_df)


def query_stock(
    ticker: str,
    market: Market,
    start_date: str,
    end_date: str,
    file_path: str,
    adjust: str = "qfq",
    period: str = "daily",
    freq: str = "1",
    listing_date: str | None = None,
    suspended_days: set[str] | None = None,
    source: str = "auto",
    allow_partial: bool | None = None,
    include_adjust_factor: bool = False,
    adjust_factor_file: str | None = None,
) -> tuple[str, str]:
    """查询指定市场的股票历史行情并输出 CSV。

    参数:
        ticker: 股票代码
        market: ``a`` / ``hk`` / ``us``
        start_date: 开始日期 ``YYYY-MM-DD``
        end_date: 结束日期 ``YYYY-MM-DD``
        file_path: 输出 CSV 路径
        adjust: 复权方式(仅 daily),``qfq`` / ``hfq`` / ``none``
        period: ``daily`` 默认 / ``min``(仅 A 股,多源故障切换)
        freq: 分钟粒度 1/5/15/30/60,默认 1
        listing_date: 可选上市日期 ``YYYY-MM-DD``，用于放行上市前空页
        suspended_days: 可选停牌日期集合（仅 min 模式用于独立停牌证据豁免）
        source: ``auto`` 默认 / 显式源名(如 ``tencent``/``sina``/``eastmoney``/``baostock``)
        allow_partial: 覆盖不足时是否降级返回最宽可用数据并标注 Warning（默认读取配置，缺省 False）
        include_adjust_factor: 是否同时输出 A 股复权因子副表 CSV（默认 False）
        adjust_factor_file: 可选复权因子副表输出路径；指定时自动启用双表输出
    """
    validate_period(period)
    want_af = bool(include_adjust_factor or adjust_factor_file)
    if want_af and market != "a":
        raise ValueError("include_adjust_factor / adjust_factor_file 仅支持 A 股(market='a')")
    if period == "min":
        if market != "a":
            raise ValueError("period=min 仅支持 A 股(腾讯源),港股/美股请用 period=daily")
        out_path, summary = _query_stock_a_min(
            ticker,
            start_date,
            end_date,
            file_path,
            freq,
            suspended_days=suspended_days,
            source=source,
            allow_partial=allow_partial,
        )
        if want_af:
            af_path, af_rows = _write_adjust_factor_sidecar(
                ticker, start_date, end_date, file_path, adjust_factor_file
            )
            summary = f"{summary}\nAdjust factor CSV written to {af_path} ({af_rows} rows)"
        return out_path, summary

    start_fmt = datetime.strptime(start_date, "%Y-%m-%d").strftime("%Y%m%d")
    end_fmt = datetime.strptime(end_date, "%Y-%m-%d").strftime("%Y%m%d")

    if market == "a":
        evidence = resolve_security_trading_evidence(
            ticker,
            market="a",
            listing_date=listing_date,
            suspended_days=suspended_days,
        )
        expected_plan = build_cn_daily_expected_plan(
            start_date,
            end_date,
            listing_date=evidence.listing_date,
            suspended_days=evidence.suspended_days,
            verified_trading_days=evidence.verified_trading_days,
        )
        candidates = _query_stock_a_daily(
            ticker,
            start_date,
            end_date,
            start_fmt,
            end_fmt,
            adjust,
            listing_date=evidence.listing_date,
            suspended_days=evidence.suspended_days,
            verified_trading_days=evidence.verified_trading_days,
            expected_plan=expected_plan,
        )
    elif market == "hk":
        candidates = _query_stock_hk_daily(
            ticker, start_date, end_date, start_fmt, end_fmt, adjust, listing_date=listing_date
        )
    elif market == "us":
        candidates = _query_stock_us_daily(
            ticker, start_date, end_date, start_fmt, end_fmt, adjust, listing_date=listing_date
        )
    else:
        raise ValueError(f"Unsupported market: {market}")

    res = get_router().fetch(
        f"stock_{market}_daily", candidates, allow_partial=allow_partial, source=source
    )
    out_path, summary = format_csv_output(
        res.df, file_path, source_label=res.format_label(), warning=res.warning
    )
    if market == "a" and want_af:
        af_path, af_rows = _write_adjust_factor_sidecar(
            ticker, start_date, end_date, file_path, adjust_factor_file
        )
        summary = f"{summary}\nAdjust factor CSV written to {af_path} ({af_rows} rows)"
    return out_path, summary


def _resolve_via_sina(keyword: str) -> pd.DataFrame:
    """用新浪 suggest API 按名称反查股票代码(支持简称与全称)。

    新浪返回 GBK 编码,逗号分隔字段:[名称,类型,代码,带前缀代码,简称,...,关联字段]。
    - 类型 11 = 股票;简称搜索时直接命中类型11行
    - 全称搜索时,结果多为持有该股的基金(类型201),但每条关联字段含
      ``sh600519|贵州茅台酒股份有限公司|权重``,从中提取 sh/sz+6位代码去重

    返回 DataFrame(代码,名称),无结果返回空 DataFrame。
    """
    r = requests.get(
        "https://suggest3.sinajs.cn/suggest/type=",
        params={"key": keyword},
        timeout=10,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    r.encoding = "gbk"

    m = re.search(r'suggestvalue="(.*)"', r.text, re.S)
    if not m or not m.group(1):
        return pd.DataFrame(columns=["代码", "名称"])

    rows = []
    seen = set()
    for cand in m.group(1).split(";"):
        if not cand:
            continue
        parts = cand.split(",")
        typ = parts[1] if len(parts) > 1 else ""
        prefix_code = parts[3] if len(parts) > 3 else ""
        name = parts[4] if len(parts) > 4 else ""
        if typ == "11" and prefix_code and prefix_code not in seen:
            seen.add(prefix_code)
            rows.append({"代码": re.sub(r"^(sh|sz)", "", prefix_code), "名称": name})
        for field in parts:
            mm = re.search(r"\b(sh|sz)(\d{6})\|", field)
            if mm:
                code = mm.group(2)
                if code not in seen:
                    seen.add(code)
                    rows.append({"代码": code, "名称": name})
    return pd.DataFrame(rows, columns=["代码", "名称"]) if rows else pd.DataFrame(columns=["代码", "名称"])


def _resolve_via_eastmoney(keyword: str) -> pd.DataFrame:
    df = ak.stock_zh_a_spot_em()
    if df is None or df.empty:
        return pd.DataFrame(columns=["代码", "名称"])
    mask = df["名称"].astype(str).str.contains(keyword, na=False, regex=False)
    return df[mask][["代码", "名称"]].copy()


def resolve_stock_code(keyword: str, file_path: str) -> tuple[str, str]:
    """股票名称(简称或全称)→ 代码候选列表,输出 CSV。

    首选新浪 suggest API(支持全称反查);新浪失败或无结果时降级
    akshare ``stock_zh_a_spot_em()`` 全表按简称 contains 匹配(仅简称有效)。
    - 简称(如"茅台")→ 新浪类型11直接命中
    - 全称(如"贵州茅台酒股份有限公司")→ 新浪从关联字段提取代码
    - 城投/非上市发行人 → 候选为空(不报错)

    多候选时返回全部,Agent/用户从中选,再调 ``query_stock`` 查行情。
    """
    if not keyword:
        raise ValueError("resolve_stock_code requires keyword")

    candidates = [
        SourceCandidate(vendor="sina", region="cn", fetcher=lambda: _resolve_via_sina(keyword)),
        SourceCandidate(vendor="eastmoney", region="cn", fetcher=lambda: _resolve_via_eastmoney(keyword)),
    ]
    try:
        res = get_router().fetch("resolve_stock_code", candidates)
        return format_csv_output(res.df, file_path, source_label=res.format_label())
    except ValueError:
        return format_csv_output(pd.DataFrame(columns=["代码", "名称"]), file_path)
