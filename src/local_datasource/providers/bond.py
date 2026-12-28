"""中国境内债券(标债)数据 provider。

国债收益率曲线与交易所行情走 akshare;信用债发行信息直连中国货币网
(akshare 的 ``bond_info_cm`` 因货币网改版断裂,见 ``_bond_info_cm_direct``)。

已知限制(akshare 免费层):
- 中债估值 YTM / 全价:无(Wind/中债登付费)
- 标债赎回回售条款详情 / 票息 / 到期日 / 剩余期限:无(在募集说明书里)
- bond_info_detail_cm 接口有上游 bug,本期不调用
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Literal

import akshare as ak
import pandas as pd
import requests

from local_datasource.config import load_config
from local_datasource.formatters import format_csv_output
from local_datasource.providers.ak_compat import call_ak
from local_datasource.providers.common import filter_by_date
from local_datasource.providers.router import BusinessInputError


BondKind = Literal["yield_curve", "issue_info", "credit_daily", "repo"]

_YIELD_CURVE_CHUNK_DAYS = 300
_YIELD_CURVE_RETRY_SLEEP = 1.0
_REPO_FIXING_CHUNK_DAYS = 28
_REPO_BLTN_MAX_DAYS = 60
_CM_PR_BLTN_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-dlrp/PrDlyBltn"
_CM_PR_MARK_JSON = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/currency/pr-dly-bltn-mark.json"
_CM_PR_DR_JSON = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/currency/pr-dly-bltn-interbank-mark.json"
_EXCHANGE_REPO_ALIASES = {
    "GC001": "204001",
    "GC007": "204007",
    "GC014": "204014",
    "GC028": "204028",
    "R-001": "131810",
    "R-007": "131801",
    "R-014": "131802",
    "R-028": "131803",
}
_FR_SERIES = ("FR001", "FR007", "FR014")
_FDR_SERIES = ("FDR001", "FDR007", "FDR014")
_FIXING_SERIES = (*_FR_SERIES, *_FDR_SERIES)

# --- 中国货币网直连(issue_info) ---
# akshare 的 bond_info_cm 断裂根因(2026-09 实测):货币网改版后,列表接口
# BondMarketInfoList2 强制要求 bondType —— 不带时返回错误结构
# {total, pageTotalSize, errorMsg:'债券类型必选'},没有 pageTotal 键,
# akshare ≤1.18.94 读该键即 KeyError;其文档指向的查询页也已 403 下线,
# 最新 1.18.94 未修复。bondType 不支持多值/通配(实测 403),零结果返回正常
# 空结构。故直连接口:取类型字典后遍历全部类型查询再合并,输出列与原
# akshare 一致。
#
# 限流实测(家庭宽带 IPv6/IPv4 与手机热点三出口一致复现):WAF(openresty)按
# "IP × 窗口请求数"限流,阈值极低 —— 无间隔连发 5 个即触发 HTTP 421(报文
# "too many connections from your internet address"),20s/5s 间隔在配额耗尽
# 后也无效,窗口需静默数分钟恢复。策略:进程级共享单条 keep-alive 连接 +
# 每请求固定间隔(把 31 个请求摊进窗口) + 421 长退避一次后放弃并如实提示。
# 注:IPv4 边缘对 Python OpenSSL 指纹返回 403(curl/Schannel 可过),无法借
# IPv4 绕限流。
_CM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/109.0.0.0 Safari/537.36",
    "Referer": "https://www.chinamoney.com.cn/",
}
_CM_DICT_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bond-md/BondBaseInfoSearchCondition"
_CM_LIST_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bond-md/BondMarketInfoList2"
_CM_PAGE_SIZE = 15
_CM_REQUEST_INTERVAL = 2.5  # 相邻请求最小间隔(秒):窗口预算摊薄,30+ 个请求 ≈ 80s
_CM_RATE_LIMIT_BACKOFF = 240  # 421 后静默退避(秒),退避后重试一次再失败则报错

_CM_LOCK = threading.Lock()
_CM_SESSION = requests.Session()
_CM_SESSION.headers.update(_CM_HEADERS)
_CM_LAST_REQUEST_AT = 0.0
_CM_CACHE_TTL_SECONDS = 600.0
_CM_CACHE: dict[tuple[str, str], tuple[float, pd.DataFrame]] = {}


class _CmRateLimited(Exception):
    """货币网窗口限流(HTTP 421):按 IP 限请求数,退避后可恢复。"""


def _cm_throttle() -> None:
    """相邻请求强制最小间隔,把请求数摊进 WAF 窗口。"""
    global _CM_LAST_REQUEST_AT
    wait = _CM_REQUEST_INTERVAL - (time.monotonic() - _CM_LAST_REQUEST_AT)
    if wait > 0:
        time.sleep(wait)
    _CM_LAST_REQUEST_AT = time.monotonic()


def _cm_post(url: str, data: dict) -> requests.Response:
    """货币网 POST(进程级单连接 keep-alive + 节流 + 互斥锁;421 判定在调用方)。"""
    with _CM_LOCK:
        _cm_throttle()
        return _CM_SESSION.post(url, data=data, timeout=30)

_CM_COLUMN_MAP = {
    "bondDefinedCode": "查询代码",
    "bondName": "债券简称",
    "bondCode": "债券代码",
    "issueStartDate": "发行日期",
    "bondType": "债券类型",
    "entyFullName": "发行人/受托机构",
    "debtRtng": "最新债项评级",
}
_CM_OUTPUT_COLUMNS = [
    "债券简称", "债券代码", "发行人/受托机构", "债券类型", "发行日期", "最新债项评级", "查询代码",
]


@lru_cache(maxsize=1)
def _cm_bond_type_codes() -> tuple[str, ...]:
    """货币网债券类型代码表(100001=国债 ... 100086=TLAC非资本债券,共 30 个)。

    代码表为站点静态配置,进程内缓存一次;失败报含"不可达"的网络指引。
    """
    try:
        r = _cm_post(_CM_DICT_URL, {})
        items = r.json()["data"]["bondType"]
        codes = tuple(str(it["bondTypeCode"]) for it in items)
    except Exception as e:
        raise ValueError(
            f"货币网债券类型字典请求失败: {e}。该源在当前网络不可达,请检查网络/代理后重试"
        ) from e
    if not codes:
        raise ValueError("货币网债券类型字典返回空,站点结构可能已变化")
    return codes


def _cm_fetch(bond_type: str, page_no: int, bond_code: str, bond_issue: str) -> dict:
    """查询单类型单页;网络异常重试一次(2s),421 长退避一次再失败即抛限流。

    HTTP 421 = WAF 窗口限流:先静默 4 分钟让窗口恢复,重试一次仍 421 则抛
    专用限流异常由上层中止并如实提示(绝不带着限流继续打)。
    """
    payload = {
        "pageNo": str(page_no),
        "pageSize": str(_CM_PAGE_SIZE),
        "bondName": "",
        "bondCode": bond_code,
        "issueEnty": bond_issue,
        "bondType": bond_type,
        "bondSpclPrjctVrty": "",
        "couponType": "",
        "issueYear": "",
        "entyDefinedCode": "",
        "rtngShrt": "",
    }
    rate_limited = False
    last_exc: Exception | None = None
    for attempt in range(2):  # attempt 0:正常;attempt 1:421 退避后或网络错误 2s 后
        if attempt:
            time.sleep(_CM_RATE_LIMIT_BACKOFF if rate_limited else 2)
        try:
            r = _cm_post(_CM_LIST_URL, payload)
            if r.status_code == 421:
                rate_limited = True
                continue
            data = r.json().get("data") or {}
            if "errorMsg" in data:
                raise ValueError(f"货币网拒绝查询({data['errorMsg']})")
            return data
        except _CmRateLimited:
            raise
        except Exception as e:  # noqa: BLE001 - 网络失败类型不定,统一重试后汇总
            last_exc = e
    if rate_limited:
        raise _CmRateLimited("货币网窗口限流(HTTP 421),退避重试后仍限流")
    raise ValueError(f"bondType={bond_type} 第{page_no}页: {last_exc}") from last_exc


def _fetch_one_type(bond_type: str, bond_code: str, bond_issue: str) -> list[dict]:
    """查询单类型全部页(首页满页时按 pageTotal 翻余页)。"""
    data = _cm_fetch(bond_type, 1, bond_code, bond_issue)
    rows = list(data.get("resultList") or [])
    for page in range(2, int(data.get("pageTotal") or 1) + 1):
        rows += _cm_fetch(bond_type, page, bond_code, bond_issue).get("resultList") or []
    return rows


def _bond_info_cm_direct(bond_code: str = "", bond_issue: str = "") -> pd.DataFrame:
    """直连货币网债券信息列表,输出与 akshare bond_info_cm 相同的 7 个中文列。

    串行遍历全部债券类型(进程级单条 keep-alive 连接 + 每请求节流),合并
    去重;任一类型重试后仍失败则整体报错并列出失败类型 —— 绝不静默返回缺
    类型的残缺结果。触发 WAF 窗口限流(HTTP 421)时先退避 4 分钟重试一次,
    仍限流则中止剩余请求并如实提示。
    """
    codes = _cm_bond_type_codes()
    cache_key = (bond_code, bond_issue)
    with _CM_LOCK:
        cached = _CM_CACHE.get(cache_key)
        if cached is not None:
            ts, cached_df = cached
            if (time.monotonic() - ts) < _CM_CACHE_TTL_SECONDS:
                return cached_df.copy()

    failures: list[str] = []
    collected: list[dict] = []
    rate_limited = False
    for t in codes:
        try:
            collected += _fetch_one_type(t, bond_code, bond_issue)
        except _CmRateLimited:
            rate_limited = True
            break
        except Exception as e:  # noqa: BLE001 - 单类型失败汇总后统一报错
            failures.append(f"{t}({e})")
    if rate_limited:
        raise ValueError(
            "货币网窗口限流(HTTP 421,按 IP 限窗口内请求数,静默数分钟可恢复)。"
            "已自动退避重试一次仍限流:请稍候数分钟再试;同一会话内对同一"
            "发行人/代码的重复查询建议走 download 缓存"
        )
    if failures:
        raise ValueError(
            f"货币网债券信息查询有 {len(failures)}/{len(codes)} 个债券类型失败: "
            f"{'; '.join(failures)}。该源在当前网络不可达或不稳定,请重试;"
            f"若持续失败请检查网络/代理"
        )
    if not collected:
        return pd.DataFrame(columns=_CM_OUTPUT_COLUMNS)
    df = pd.DataFrame(collected).rename(columns=_CM_COLUMN_MAP)
    df = df.drop_duplicates(subset=["查询代码", "债券代码", "债券简称"])
    result = df[_CM_OUTPUT_COLUMNS]
    with _CM_LOCK:
        _CM_CACHE[cache_key] = (time.monotonic(), result.copy())
    return result


def _normalize_bond_code(code: str) -> str:
    """将债券代码归一为 akshare 所需格式。"""
    stripped = re.sub(r"\.(IB|SH|SZ|sh|sz|ib)$", "", code)
    if stripped.isdigit():
        return stripped
    if re.match(r"^(sh|sz|bj)\d+$", stripped, re.IGNORECASE):
        return stripped.lower()
    raise ValueError(f"Invalid bond code: {code}")


def _query_yield_curve(start_date: str, end_date: str) -> pd.DataFrame:
    """国债到期收益率曲线(bond_china_yield)：自动按 <=300 天切片合并去重。"""
    start_dt = datetime.strptime(start_date[:10], "%Y-%m-%d")
    end_dt = datetime.strptime(end_date[:10], "%Y-%m-%d")
    if start_dt > end_dt:
        raise ValueError(f"start_date({start_date}) 不能晚于 end_date({end_date})")

    frames: list[pd.DataFrame] = []
    failed_chunks: list[str] = []
    cursor = start_dt
    last_exc: Exception | None = None
    while cursor <= end_dt:
        chunk_end = min(cursor + timedelta(days=_YIELD_CURVE_CHUNK_DAYS - 1), end_dt)
        c_start = cursor.strftime("%Y-%m-%d")
        c_end = chunk_end.strftime("%Y-%m-%d")
        chunk_err: Exception | None = None
        for attempt in range(2):
            if attempt:
                time.sleep(_YIELD_CURVE_RETRY_SLEEP)
            try:
                part = ak.bond_china_yield(
                    start_date=cursor.strftime("%Y%m%d"),
                    end_date=chunk_end.strftime("%Y%m%d"),
                )
                if part is not None and not part.empty:
                    frames.append(part)
                chunk_err = None
                break
            except Exception as exc:  # noqa: BLE001 - 单切片重试后仍失败必须显式报错，拒绝静默缺洞
                chunk_err = exc
        if chunk_err is not None:
            last_exc = chunk_err
            failed_chunks.append(f"{c_start}~{c_end}({chunk_err})")
        cursor = chunk_end + timedelta(days=1)

    if failed_chunks:
        raise ValueError(
            f"yield_curve 分片请求失败，拒绝返回缺洞数据 ({'; '.join(failed_chunks)})"
        ) from last_exc

    if not frames:
        raise ValueError(f"No yield curve data between {start_date} and {end_date}")

    df = pd.concat(frames, ignore_index=True)
    if "日期" in df.columns:
        df["日期"] = pd.to_datetime(df["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
        subset = ["曲线名称", "日期"] if "曲线名称" in df.columns else ["日期"]
        df = df.drop_duplicates(subset=subset, keep="last")
        df = filter_by_date(df, start_date=start_date[:10], end_date=end_date[:10], date_col="日期")
        df = df.sort_values(subset).reset_index(drop=True)
    return df


def _query_issue_info(bond_code: str) -> pd.DataFrame:
    """信用债发行信息(直连货币网),精确过滤排除子串误匹配。

    实测按代码查询会返回子串误命中(如 2180495 命中 112180495 的存单),
    必须精确匹配 df['债券代码']==code 后再返回。
    """
    code = _normalize_bond_code(bond_code)
    df = _bond_info_cm_direct(bond_code=code)
    if df.empty:
        raise ValueError(f"No bond found for code: {bond_code}")
    df = df[df["债券代码"].astype(str) == code].copy()
    if df.empty:
        raise ValueError(f"No exact match for bond code: {bond_code}")
    return df


def _query_issue_info_by_issuer(issuer: str) -> pd.DataFrame:
    """按发行人查,返回最新一只标债(按发行日期降序取首条)。

    用户场景:给发行人名 → 拿到一个债券代码 → 链路继续查债信息/财务。
    故只返回最新一只,不返回全部列表。无代码/无日期的注册类记录
    (债券代码='---')在降序排序中自然沉底,不会入选。
    """
    df = _bond_info_cm_direct(bond_issue=issuer)
    if df.empty:
        raise ValueError(f"No bond found for issuer: {issuer}")
    # 发行日期降序,取最新一只
    df = df.sort_values("发行日期", ascending=False).head(1).copy()
    return df


def _query_credit_daily(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    """信用债交易所历史日行情(bond_zh_hs_daily_sina),按日期过滤。"""
    if not re.match(r"^(sh|sz)\d+$", symbol, re.IGNORECASE):
        raise ValueError(f"credit_daily symbol must be like sh019623, got: {symbol}")
    df = call_ak(ak, "bond_zh_hs_daily_sina", "bond_zh_hs_daily", symbol=symbol.lower())
    if df.empty:
        raise ValueError(f"No data returned for {symbol}")
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return df[(df["date"] >= start_date) & (df["date"] <= end_date)].copy()


def _fetch_repo_fixing_df(
    sym: str,
    start_date: str | None,
    end_date: str | None,
) -> pd.DataFrame:
    if start_date and end_date:
        s_dt = datetime.strptime(start_date[:10], "%Y-%m-%d")
        e_dt = datetime.strptime(end_date[:10], "%Y-%m-%d")
        if s_dt > e_dt:
            raise ValueError(f"start_date({start_date}) 不能晚于 end_date({end_date})")
        frames: list[pd.DataFrame] = []
        cursor = s_dt
        while cursor <= e_dt:
            chunk_end = min(cursor + timedelta(days=_REPO_FIXING_CHUNK_DAYS - 1), e_dt)
            part = call_ak(
                ak,
                "interest_rate_repo_hist_cm",
                "repo_rate_hist",
                start_date=cursor.strftime("%Y%m%d"),
                end_date=chunk_end.strftime("%Y%m%d"),
            )
            if part is not None and not part.empty:
                frames.append(part)
            cursor = chunk_end + timedelta(days=1)
        if not frames:
            raise ValueError(f"No repo fixing data between {start_date} and {end_date}")
        df = pd.concat(frames, ignore_index=True)
    else:
        if sym == "FRR":
            f1 = call_ak(ak, "interest_rate_repo_query_cm", "repo_rate_query", symbol="回购定盘利率")
            f2 = call_ak(ak, "interest_rate_repo_query_cm", "repo_rate_query", symbol="银银间回购定盘利率")
            f1 = f1.copy()
            f2 = f2.copy()
            f1["date"] = pd.to_datetime(f1["date"], errors="coerce").dt.strftime("%Y-%m-%d")
            f2["date"] = pd.to_datetime(f2["date"], errors="coerce").dt.strftime("%Y-%m-%d")
            df = f1.merge(f2, on="date", how="outer")
        elif sym.startswith("FDR"):
            df = call_ak(ak, "interest_rate_repo_query_cm", "repo_rate_query", symbol="银银间回购定盘利率")
        else:
            df = call_ak(ak, "interest_rate_repo_query_cm", "repo_rate_query", symbol="回购定盘利率")
    if df is None or df.empty:
        raise ValueError(f"No repo fixing data for {sym}")
    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df = filter_by_date(df, start_date=start_date, end_date=end_date, date_col="date")
    df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)
    if sym in _FIXING_SERIES and sym in df.columns:
        return df[["date", sym]].copy()
    if sym == "FR":
        target_series = _FR_SERIES
    elif sym == "FDR":
        target_series = _FDR_SERIES
    else:
        target_series = _FIXING_SERIES
    keep = ["date"] + [c for c in target_series if c in df.columns]
    if len(keep) == 1:
        return df
    return df[keep].copy()


def _parse_pr_bltn_payload(payload: dict, fallback_date: str) -> pd.DataFrame:
    data_meta = payload.get("data") or {}
    day = str(data_meta.get("lastDate") or fallback_date)[:10]
    recs = payload.get("records") or []
    rows = []
    for rec in recs:
        rows.append({
            "date": day,
            "symbol": rec.get("instrmntCd"),
            "open": pd.to_numeric(rec.get("openRepoRate"), errors="coerce"),
            "close": pd.to_numeric(rec.get("clsngRepoRate"), errors="coerce"),
            "weighted_avg": pd.to_numeric(rec.get("wghtdAvgRepoRate") or rec.get("wghtdAvgRate"), errors="coerce"),
            "volume": pd.to_numeric(rec.get("trdVol") or rec.get("trdngVol"), errors="coerce"),
        })
    return pd.DataFrame(rows)


def _query_repo(
    symbol: str | None,
    start_date: str | None,
    end_date: str | None,
) -> tuple[pd.DataFrame, str, str | None]:
    sym = (symbol or "FRR").strip().upper()
    if bool(start_date) != bool(end_date):
        raise ValueError("start_date 与 end_date 需成对提供")
    if start_date and end_date and start_date[:10] > end_date[:10]:
        raise ValueError(f"start_date({start_date}) 不能晚于 end_date({end_date})")
    timeout = float(load_config().routing.timeout_seconds)
    eff_timeout = timeout if timeout > 0 else 15.0
    headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.chinamoney.com.cn/"}

    # 1. 定盘利率: FRR/FR/FDR/FR001/FR007/FR014/FDR001/FDR007/FDR014
    if sym in ("FRR", "FR", "FDR") or sym in _FIXING_SERIES:
        return _fetch_repo_fixing_df(sym, start_date, end_date), "chinamoney", None

    # 2. 银银间质押回购 DR/DR001/DR007
    if sym in ("DR", "DR001", "DR007", "DR014"):
        if start_date and end_date:
            df = _fetch_repo_fixing_df("FDR", start_date, end_date)
            warn = (
                "ChinaMoney 公开历史接口仅提供银银间回购定盘利率（FDR001/FDR007/FDR014）；"
                "DR 加权回购行情公报仅提供最新快照（省略起止日期可查快照）"
            )
            return df, "chinamoney", warn
        resp = requests.get(_CM_PR_DR_JSON, headers=headers, timeout=eff_timeout)
        resp.raise_for_status()
        df = _parse_pr_bltn_payload(resp.json(), datetime.now().strftime("%Y-%m-%d"))
        if sym != "DR" and not df.empty:
            df = df[df["symbol"] == sym].copy()
        if df.empty:
            raise ValueError(f"No DR repo snapshot data for {sym}")
        return df.reset_index(drop=True), "chinamoney", None

    # 3. 银行间质押回购 R/R001/R007
    if sym in ("R", "R001", "R007", "R014"):
        if start_date and end_date:
            s_dt = pd.Timestamp(start_date[:10])
            e_dt = pd.Timestamp(end_date[:10])
            span = (e_dt - s_dt).days
            if span > _REPO_BLTN_MAX_DAYS:
                raise BusinessInputError(
                    f"银行间 R 回购公报按日拉取，单次跨度 {span} 天超过上限 {_REPO_BLTN_MAX_DAYS} 天，请缩小起止区间"
                )
            frames: list[pd.DataFrame] = []
            for d in pd.date_range(s_dt, e_dt, freq="D"):
                if d.weekday() >= 5:
                    continue
                d_str = d.strftime("%Y-%m-%d")
                payload = {"lang": "cn", "indexType": "markVOList", "searchDate": d_str}
                resp = None
                for attempt in range(2):
                    if attempt:
                        time.sleep(_CM_RATE_LIMIT_BACKOFF)
                    resp = _cm_post(_CM_PR_BLTN_URL, payload)
                    if resp.status_code == 421:
                        continue
                    break
                assert resp is not None
                if resp.status_code == 421:
                    raise ValueError(
                        "货币网窗口限流(HTTP 421,按 IP 限窗口内请求数,静默数分钟可恢复)。"
                        "已自动退避重试一次仍限流，请稍候数分钟再试或缩小区间"
                    )
                resp.raise_for_status()
                part = _parse_pr_bltn_payload(resp.json(), d_str)
                if not part.empty:
                    frames.append(part)
            if not frames:
                raise ValueError(f"No R repo data for {sym} between {start_date} and {end_date}")
            df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["date", "symbol"])
        else:
            resp = requests.get(_CM_PR_MARK_JSON, headers=headers, timeout=eff_timeout)
            resp.raise_for_status()
            df = _parse_pr_bltn_payload(resp.json(), datetime.now().strftime("%Y-%m-%d"))
        if sym != "R" and not df.empty:
            df = df[df["symbol"] == sym].copy()
        if df.empty:
            raise ValueError(f"No R repo data for {sym}")
        return df.sort_values(["date", "symbol"]).reset_index(drop=True), "chinamoney", None

    # 4. 交易所逆回购: GC001/204001/R-001/131810 等
    code = _EXCHANGE_REPO_ALIASES.get(sym, sym)
    if re.fullmatch(r"\d{6}", code):
        raw = ak.bond_repo_hist_em(symbol=code)
        if raw is None or raw.empty:
            raise ValueError(f"No exchange repo data for {symbol} ({code})")
        df = raw.rename(
            columns={
                "日期": "date",
                "开盘": "open",
                "最高": "high",
                "最低": "low",
                "收盘": "close",
                "成交量": "volume",
                "成交额": "amount",
            }
        )
        keep = [c for c in ("date", "open", "high", "low", "close", "volume", "amount") if c in df.columns]
        df = filter_by_date(df[keep], start_date=start_date, end_date=end_date, date_col="date")
        if df.empty:
            raise ValueError(f"No exchange repo data for {symbol} between {start_date} and {end_date}")
        return df.sort_values("date").reset_index(drop=True), "eastmoney", None

    raise ValueError(
        f"Unsupported repo symbol: {symbol}(支持: FRR/FR/FDR/FR001/FR007/FDR007/DR/DR001/DR007/R/R001/R007/GC001/GC007/R-001/204001/131810)"
    )


def query_bond(
    kind: BondKind,
    file_path: str,
    start_date: str | None = None,
    end_date: str | None = None,
    bond_code: str | None = None,
    symbol: str | None = None,
    bond_issue: str | None = None,
) -> tuple[str, str]:
    """查询中国境内债券数据并输出 CSV。"""
    source_label: str | None = None
    warning: str | None = None
    if kind == "yield_curve":
        if not start_date or not end_date:
            raise ValueError("yield_curve requires start_date and end_date")
        df = _query_yield_curve(start_date, end_date)
    elif kind == "issue_info":
        if bond_code and bond_issue:
            raise ValueError("issue_info: bond_code 与 bond_issue 互斥")
        if bond_code:
            df = _query_issue_info(bond_code)
        elif bond_issue:
            df = _query_issue_info_by_issuer(bond_issue)
        else:
            raise ValueError("issue_info requires bond_code or bond_issue")
    elif kind == "credit_daily":
        if not symbol or not start_date or not end_date:
            raise ValueError("credit_daily requires symbol, start_date, end_date")
        df = _query_credit_daily(symbol, start_date, end_date)
    elif kind == "repo":
        df, source_label, warning = _query_repo(symbol, start_date, end_date)
    else:
        raise ValueError(f"Unsupported bond kind: {kind}")

    if df.empty:
        raise ValueError(f"No data returned for bond kind={kind}")

    return format_csv_output(df, file_path, source_label=source_label, warning=warning)
