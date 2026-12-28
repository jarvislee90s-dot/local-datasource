"""多源路由器：厂商级熔断冷却、错误分类、Half-Open 探测与会话区域偏好。"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
import re
import threading
import time
from typing import Literal

import pandas as pd
import requests

from local_datasource.config import RoutingConfig, load_config
from local_datasource.providers.common import (
    CoverageError,
    EmptySourceError,
    UpstreamRateLimitError,
)
from local_datasource.providers.schema import SchemaDriftError


Region = Literal["cn", "overseas"]

_HARD_ERROR_KEYWORDS: tuple[str, ...] = (
    "429",
    "403",
    "502",
    "503",
    "504",
    "timeout",
    "timed out",
    "不可达",
    "rate limit",
    "too many",
    "connection",
    "proxy",
    "ssl",
)

_EMPTY_ERROR_KEYWORDS: tuple[str, ...] = (
    "no data",
    "返回空",
    "无数据",
    "empty",
)


class BusinessInputError(ValueError):
    """业务参数或前置护栏错误：立即上抛，不切源不冷却。"""


class LocalQuotaFullError(RuntimeError):
    """本地并发配额已满：立即切源，但不冷却健康厂商。"""


@dataclass
class SourceCandidate:
    """单个候选数据源描述。"""

    vendor: str
    region: Region
    fetcher: Callable[[], pd.DataFrame]
    note: str | None = None
    use_timeout: bool | None = None


@dataclass
class FetchResult:
    """路由拉取结果。"""

    df: pd.DataFrame
    source: str
    fallback_from: str | None = None
    note: str | None = None
    warning: str | None = None

    def format_label(self) -> str:
        """格式化为紧凑 Source 标注。"""
        if self.fallback_from is not None:
            if self.note:
                return f"{self.source} (fallback, {self.note})"
            return f"{self.source} (fallback)"
        if self.note:
            return f"{self.source} ({self.note})"
        return self.source


@dataclass
class _VendorHealth:
    failures: int = 0
    cooldown_until: float = 0.0
    region: Region | None = None
    last_probe_at: float = 0.0


def _df_coverage_score(df: pd.DataFrame) -> tuple[int, float]:
    """评估 partial_df 覆盖广度：(行数, 时间跨度秒数)。"""
    n = len(df)
    for col in ("datetime", "date", "日期"):
        if col in df.columns and n > 0:
            try:
                ts = pd.to_datetime(df[col], errors="coerce").dropna()
                if not ts.empty:
                    return (n, float((ts.max() - ts.min()).total_seconds()))
            except Exception:
                pass
    return (n, 0.0)


def _merge_warnings(*parts: str | None) -> str | None:
    cleaned = [str(p).strip() for p in parts if p and str(p).strip()]
    return "; ".join(cleaned) if cleaned else None


def classify_error(exc: Exception) -> Literal["business", "empty", "coverage", "local_busy", "unsupported", "hard"]:
    """将异常归类为 business（不切源不冷却）、coverage（切源不冷却且全败重抛）、empty（切源不冷却）、local_busy（切源不冷却）、unsupported（接口缺失/版本不匹配，切源不冷却）或 hard（切源并冷却）。"""
    if isinstance(exc, CoverageError):
        return "coverage"
    if isinstance(exc, BusinessInputError):
        return "business"
    if isinstance(exc, EmptySourceError):
        return "empty"
    if isinstance(exc, LocalQuotaFullError):
        return "local_busy"
    if isinstance(exc, (AttributeError, ImportError, ModuleNotFoundError)):
        return "unsupported"
    if isinstance(
        exc,
        (
            UpstreamRateLimitError,
            SchemaDriftError,
            TimeoutError,
            FuturesTimeoutError,
            ConnectionError,
            OSError,
            requests.RequestException,
        ),
    ):
        return "hard"

    msg = str(exc).lower()
    if any(kw in msg for kw in _HARD_ERROR_KEYWORDS):
        return "hard"
    if any(kw in msg for kw in _EMPTY_ERROR_KEYWORDS) or re.search(r"\bno\s+\w*\s*data\b", msg):
        return "empty"
    return "hard"


class SourceRouter:
    """多源路由器，维护跨数据集共享的厂商级熔断表与会话区域偏好。"""

    def __init__(
        self,
        routing_config: RoutingConfig | None = None,
        clock: Callable[[], float] | None = None,
        max_in_flight: int = 2,
        stale_slot_seconds: float = 120.0,
    ) -> None:
        self._uses_default_config = routing_config is None
        self._config = routing_config if routing_config is not None else load_config().routing
        self._clock = clock if clock is not None else time.monotonic
        self._max_in_flight = max(1, int(max_in_flight))
        self._stale_slot_seconds = max(0.0, float(stale_slot_seconds))
        self._lock = threading.Lock()
        self._vendor_health: dict[str, _VendorHealth] = {}
        self._vendor_slots: dict[str, list[tuple[int, float]]] = {}
        self._next_slot_id: int = 0
        self._preferred_region: Region | None = None

    def reset(self) -> None:
        """清空厂商健康表与会话区域偏好。"""
        with self._lock:
            self._vendor_health.clear()
            self._vendor_slots.clear()
            self._preferred_region = None

    def _acquire_slot(self, vendor: str) -> int | None:
        wall_now = time.monotonic()
        with self._lock:
            slots = self._vendor_slots.get(vendor)
            if slots is None:
                slots = []
                self._vendor_slots[vendor] = slots
            if self._stale_slot_seconds > 0:
                cutoff = wall_now - self._stale_slot_seconds
                slots[:] = [(sid, ts) for sid, ts in slots if ts >= cutoff]
            if len(slots) >= self._max_in_flight:
                return None
            self._next_slot_id += 1
            sid = self._next_slot_id
            slots.append((sid, wall_now))
            return sid

    def _release_slot(self, vendor: str, sid: int) -> None:
        with self._lock:
            slots = self._vendor_slots.get(vendor)
            if slots is not None:
                slots[:] = [(s, ts) for s, ts in slots if s != sid]

    def is_in_cooldown(self, vendor: str) -> bool:
        """判断厂商当前是否处于冷却期内。"""
        now = self._clock()
        with self._lock:
            health = self._vendor_health.get(vendor)
            if health is None:
                return False
            return now < health.cooldown_until

    def _remaining_cooldown(self, vendor: str, now: float) -> float:
        with self._lock:
            health = self._vendor_health.get(vendor)
            if health is None:
                return 0.0
            return max(0.0, health.cooldown_until - now)

    def _record_hard_failure(self, vendor: str, region: Region) -> None:
        now = self._clock()
        steps = self._config.cooldown_steps
        with self._lock:
            health = self._vendor_health.get(vendor)
            if health is None:
                health = _VendorHealth(failures=0, cooldown_until=0.0, region=region)
                self._vendor_health[vendor] = health
            health.failures += 1
            health.region = region
            if steps:
                idx = min(health.failures - 1, len(steps) - 1)
                cooldown_sec = float(steps[idx])
            else:
                cooldown_sec = 0.0
            health.cooldown_until = now + cooldown_sec

    def _record_success(self, vendor: str, region: Region, *, is_half_open: bool, ordered_regions: set[Region]) -> None:
        with self._lock:
            self._vendor_health.pop(vendor, None)
            other_failed = sum(
                1
                for h in self._vendor_health.values()
                if h.region is not None and h.region != region and h.failures >= 1
            )
            if other_failed >= 2 or (is_half_open and any(r != region for r in ordered_regions)):
                self._preferred_region = region

    def _invoke(
        self,
        vendor: str,
        fetcher: Callable[[], pd.DataFrame],
        *,
        use_timeout: bool,
    ) -> pd.DataFrame:
        sid = self._acquire_slot(vendor)
        if sid is None:
            raise LocalQuotaFullError(f"{vendor} 在途请求已达上限({self._max_in_flight})")

        timeout = float(self._config.timeout_seconds)
        if not use_timeout or timeout <= 0:
            try:
                return fetcher()
            finally:
                self._release_slot(vendor, sid)

        def _run() -> pd.DataFrame:
            try:
                return fetcher()
            finally:
                self._release_slot(vendor, sid)

        executor = ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(_run)
        except BaseException:
            self._release_slot(vendor, sid)
            executor.shutdown(wait=False, cancel_futures=True)
            raise
        try:
            return future.result(timeout=timeout)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def fetch(
        self,
        dataset: str,
        candidates: Sequence[SourceCandidate],
        *,
        use_timeout: bool = True,
        allow_partial: bool | None = None,
        source: str | None = None,
    ) -> FetchResult:
        """按区域偏好与健康状态依次尝试候选数据源，必要时执行 Half-Open 探测。"""
        disabled = set(self._config.disabled_sources)
        if allow_partial is not None:
            eff_partial = bool(allow_partial)
        elif self._uses_default_config:
            eff_partial = bool(load_config().routing.allow_partial)
        else:
            eff_partial = bool(getattr(self._config, "allow_partial", False))

        explicit_source = (source or "").strip().lower()
        is_explicit = bool(explicit_source and explicit_source != "auto")
        if is_explicit:
            matched = [c for c in candidates if c.vendor.lower() == explicit_source]
            if not matched:
                valid = [c.vendor for c in candidates]
                raise BusinessInputError(
                    f"Unsupported source {source!r} for {dataset}; valid sources: {valid}"
                )
            if matched[0].vendor in disabled:
                raise BusinessInputError(
                    f"Source {matched[0].vendor!r} for {dataset} is disabled in routing.disabled_sources"
                )
            ordered = matched
            primary_vendor = matched[0].vendor
            ordered_regions = {matched[0].region}
            to_try = matched
            skipped: list[str] = []
            is_half_open = False
        else:
            active = [c for c in candidates if c.vendor not in disabled]
            if not active:
                raise ValueError(
                    f"{dataset} 所有数据源均失败: 候选源全部被 disabled_sources 禁用 "
                    f"({[c.vendor for c in candidates]})"
                )

            with self._lock:
                preferred = self._preferred_region

            if preferred is not None:
                ordered = sorted(active, key=lambda c: 0 if c.region == preferred else 1)
            else:
                ordered = list(active)

            primary_vendor = ordered[0].vendor
            ordered_regions = {c.region for c in ordered}

            healthy = [c for c in ordered if not self.is_in_cooldown(c.vendor)]
            is_half_open = False
            if healthy:
                to_try = healthy
                skipped = [f"{c.vendor}: 冷却中" for c in ordered if c not in healthy]
            else:
                now = self._clock()
                probe = min(ordered, key=lambda c: self._remaining_cooldown(c.vendor, now))
                steps = self._config.cooldown_steps
                probe_interval = min(15.0, float(steps[0]) / 2.0) if steps else 15.0
                with self._lock:
                    health = self._vendor_health.get(probe.vendor)
                    throttled = (
                        health is not None
                        and health.last_probe_at > 0
                        and (now - health.last_probe_at) < probe_interval
                    )
                    if not throttled and health is not None:
                        health.last_probe_at = now
                if throttled:
                    to_try = []
                    skipped = [
                        f"{c.vendor}: 冷却且探测节流中" if c is probe else f"{c.vendor}: 冷却中"
                        for c in ordered
                    ]
                else:
                    to_try = [probe]
                    skipped = [f"{c.vendor}: 冷却中" for c in ordered if c is not probe]
                    is_half_open = True

        attempts: list[str] = []
        last_exc: Exception | None = None
        last_coverage_exc: CoverageError | None = None
        partial_results: list[tuple[SourceCandidate, CoverageError]] = []
        soft_partial_results: list[tuple[SourceCandidate, CoverageError]] = []

        for cand in to_try:
            try:
                cand_use_timeout = use_timeout if cand.use_timeout is None else cand.use_timeout
                df = self._invoke(cand.vendor, cand.fetcher, use_timeout=cand_use_timeout)
                if df is None or df.empty:
                    raise EmptySourceError(f"{cand.vendor} 返回空数据")
            except Exception as exc:
                kind = classify_error(exc)
                if kind == "business":
                    raise
                if kind == "coverage":
                    cov_exc = exc  # type: ignore[assignment]
                    last_coverage_exc = cov_exc
                    if cov_exc.partial_df is not None and not cov_exc.partial_df.empty:
                        partial_results.append((cand, cov_exc))
                        if getattr(cov_exc, "soft_partial", False):
                            soft_partial_results.append((cand, cov_exc))
                attempts.append(f"{cand.vendor}: {exc}")
                last_exc = exc
                if kind == "hard":
                    self._record_hard_failure(cand.vendor, cand.region)
                continue

            self._record_success(
                cand.vendor,
                cand.region,
                is_half_open=is_half_open,
                ordered_regions=ordered_regions,
            )
            fallback_from = primary_vendor if cand.vendor != primary_vendor else None
            warning = df.attrs.get("coverage_warning")
            return FetchResult(
                df=df,
                source=cand.vendor,
                fallback_from=fallback_from,
                note=cand.note,
                warning=str(warning) if warning else None,
            )

        if eff_partial and partial_results:
            best_cand, best_exc = max(
                partial_results,
                key=lambda item: _df_coverage_score(item[1].partial_df),  # type: ignore[arg-type]
            )
            assert best_exc.partial_df is not None
            cov_range = best_exc.coverage_range or "unknown"
            extra_warn = best_exc.warning or best_exc.partial_df.attrs.get("coverage_warning")
            warning = _merge_warnings(
                f"partial coverage ({cov_range}, source={best_cand.vendor}): {best_exc}",
                str(extra_warn) if extra_warn else None,
            )
            fallback_from = primary_vendor if best_cand.vendor != primary_vendor else None
            return FetchResult(
                df=best_exc.partial_df,
                source=best_cand.vendor,
                fallback_from=fallback_from,
                note=best_cand.note,
                warning=warning,
            )

        if soft_partial_results:
            best_cand, best_exc = max(
                soft_partial_results,
                key=lambda item: _df_coverage_score(item[1].partial_df),  # type: ignore[arg-type]
            )
            assert best_exc.partial_df is not None
            warning = best_exc.warning or str(best_exc)
            fallback_from = primary_vendor if best_cand.vendor != primary_vendor else None
            return FetchResult(
                df=best_exc.partial_df,
                source=best_cand.vendor,
                fallback_from=fallback_from,
                note=best_cand.note,
                warning=warning,
            )

        if last_coverage_exc is not None:
            raise last_coverage_exc
        detail = "; ".join(skipped + attempts)
        raise ValueError(f"{dataset} 所有数据源均失败: {detail}") from last_exc


_router_instance: SourceRouter | None = None
_router_lock = threading.Lock()


def get_router() -> SourceRouter:
    """获取进程内 SourceRouter 单例。"""
    global _router_instance
    if _router_instance is None:
        with _router_lock:
            if _router_instance is None:
                _router_instance = SourceRouter()
    return _router_instance
