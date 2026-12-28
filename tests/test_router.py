"""离线测试: 多源路由器、厂商级熔断冷却、错误分类与会话区域偏好。"""
from __future__ import annotations

import time
from concurrent.futures import TimeoutError as FuturesTimeoutError

import pandas as pd
import pytest
import requests

from local_datasource.config import RoutingConfig
from local_datasource.providers.common import CoverageError
from local_datasource.providers.router import (
    BusinessInputError,
    EmptySourceError,
    FetchResult,
    LocalQuotaFullError,
    SourceCandidate,
    SourceRouter,
    UpstreamRateLimitError,
    classify_error,
    get_router,
)
from local_datasource.providers.schema import SchemaDriftError


def _sample_df(tag: str = "ok") -> pd.DataFrame:
    return pd.DataFrame({"date": ["2025-01-02"], "close": [10.0], "tag": [tag]})


class FakeClock:
    def __init__(self, initial: float = 1000.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_primary_hit_and_format_label() -> None:
    router = SourceRouter(RoutingConfig())
    candidates = [
        SourceCandidate(vendor="akshare_em", region="cn", fetcher=lambda: _sample_df("em")),
        SourceCandidate(vendor="akshare_tx", region="cn", fetcher=lambda: _sample_df("tx")),
    ]
    res = router.fetch("stock_daily", candidates)
    assert res.source == "akshare_em"
    assert res.fallback_from is None
    assert res.format_label() == "akshare_em"

    assert FetchResult(df=_sample_df(), source="akshare_em", note="前复权").format_label() == "akshare_em (前复权)"
    assert FetchResult(df=_sample_df(), source="baostock", fallback_from="akshare_em").format_label() == "baostock (fallback)"
    assert (
        FetchResult(df=_sample_df(), source="yfinance", fallback_from="akshare_em", note="仅日线").format_label()
        == "yfinance (fallback, 仅日线)"
    )


def test_failover_shared_vendor_cooldown_and_recovery() -> None:
    clock = FakeClock(1000.0)
    router = SourceRouter(RoutingConfig(cooldown_steps=[180, 600, 1800]), clock=clock)

    em_calls = 0

    def fail_em() -> pd.DataFrame:
        nonlocal em_calls
        em_calls += 1
        raise requests.ConnectionError("connection reset")

    cands_stock = [
        SourceCandidate(vendor="akshare_em", region="cn", fetcher=fail_em),
        SourceCandidate(vendor="akshare_tx", region="cn", fetcher=lambda: _sample_df("tx")),
    ]
    res1 = router.fetch("stock_daily", cands_stock)
    assert res1.source == "akshare_tx"
    assert res1.fallback_from == "akshare_em"
    assert res1.format_label() == "akshare_tx (fallback)"
    assert router.is_in_cooldown("akshare_em") is True
    assert em_calls == 1

    # 跨数据集共享厂商级冷却：etf_daily 直接跳过冷却中的 akshare_em
    cands_etf = [
        SourceCandidate(vendor="akshare_em", region="cn", fetcher=fail_em),
        SourceCandidate(vendor="baostock", region="cn", fetcher=lambda: _sample_df("bs")),
    ]
    res2 = router.fetch("etf_daily", cands_etf)
    assert res2.source == "baostock"
    assert res2.fallback_from == "akshare_em"
    assert em_calls == 1  # 未再次调用

    # 冷却到期自动恢复
    clock.advance(180.0)
    assert router.is_in_cooldown("akshare_em") is False
    cands_recovered = [
        SourceCandidate(vendor="akshare_em", region="cn", fetcher=lambda: _sample_df("em_ok")),
        SourceCandidate(vendor="akshare_tx", region="cn", fetcher=lambda: _sample_df("tx")),
    ]
    res3 = router.fetch("stock_daily", cands_recovered)
    assert res3.source == "akshare_em"
    assert res3.fallback_from is None


def test_exponential_backoff_and_half_open_probe() -> None:
    clock = FakeClock(2000.0)
    router = SourceRouter(RoutingConfig(cooldown_steps=[180, 600, 1800]), clock=clock)

    def boom_a() -> pd.DataFrame:
        raise TimeoutError("429 rate limit")

    def boom_b() -> pd.DataFrame:
        raise OSError("503 service unavailable")

    # 第 1 次硬故障：A -> 180s
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="vendor_a", region="cn", fetcher=boom_a),
            SourceCandidate(vendor="vendor_b", region="cn", fetcher=lambda: _sample_df("b")),
        ],
    )
    assert res.source == "vendor_b"

    # 推进 180s 到期后 A 再次硬故障：指数退避到 600s
    clock.advance(180.0)
    assert router.is_in_cooldown("vendor_a") is False
    router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="vendor_a", region="cn", fetcher=boom_a),
            SourceCandidate(vendor="vendor_b", region="cn", fetcher=lambda: _sample_df("b")),
        ],
    )
    assert router.is_in_cooldown("vendor_a") is True

    # 推进 100s，此时 A 还剩 500s；让 B 也触发第 1 次硬故障（180s）
    clock.advance(100.0)
    with pytest.raises(ValueError) as exc_info:
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="vendor_a", region="cn", fetcher=boom_a),
                SourceCandidate(vendor="vendor_b", region="cn", fetcher=boom_b),
            ],
        )
    assert "均失败" in str(exc_info.value)
    assert "vendor_b" in str(exc_info.value)
    assert exc_info.value.__cause__ is not None

    # 此时 A 剩 500s，B 剩 180s（全灭状态）。Half-Open 探测应挑剩余冷却最短的 vendor_b
    probed: list[str] = []

    def probe_a() -> pd.DataFrame:
        probed.append("vendor_a")
        return _sample_df("a")

    def probe_b() -> pd.DataFrame:
        probed.append("vendor_b")
        return _sample_df("b_recovered")

    res_probe = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="vendor_a", region="cn", fetcher=probe_a),
            SourceCandidate(vendor="vendor_b", region="cn", fetcher=probe_b),
        ],
    )
    assert probed == ["vendor_b"]
    assert res_probe.source == "vendor_b"
    assert router.is_in_cooldown("vendor_b") is False
    assert router.is_in_cooldown("vendor_a") is True


def test_empty_source_error_switches_without_cooldown() -> None:
    clock = FakeClock(3000.0)
    router = SourceRouter(RoutingConfig(), clock=clock)

    def empty_fetcher() -> pd.DataFrame:
        raise EmptySourceError("该标的在此源无数据")

    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="akshare_em", region="cn", fetcher=empty_fetcher),
            SourceCandidate(vendor="akshare_tx", region="cn", fetcher=lambda: _sample_df("tx")),
        ],
    )
    assert res.source == "akshare_tx"
    assert res.fallback_from == "akshare_em"
    # 空表不冷却厂商
    assert router.is_in_cooldown("akshare_em") is False


def test_business_errors_propagate_immediately_without_failover() -> None:
    router = SourceRouter(RoutingConfig())
    fallback_called = False

    def fallback_fetcher() -> pd.DataFrame:
        nonlocal fallback_called
        fallback_called = True
        return _sample_df("fb")

    def raise_business() -> pd.DataFrame:
        raise BusinessInputError("非法日期区间")

    with pytest.raises(BusinessInputError):
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="akshare_em", region="cn", fetcher=raise_business),
                SourceCandidate(vendor="akshare_tx", region="cn", fetcher=fallback_fetcher),
            ],
        )
    assert fallback_called is False
    assert router.is_in_cooldown("akshare_em") is False


def test_coverage_error_switches_without_cooldown_and_reraises_if_all_fail() -> None:
    router = SourceRouter(RoutingConfig())

    def raise_coverage() -> pd.DataFrame:
        raise CoverageError("分钟数据仅覆盖 2026-01-12 至 2026-01-12，请补数")

    # 主源 CoverageError 时不冷却，且切到备选源
    res = router.fetch(
        "stock_min",
        [
            SourceCandidate(vendor="sina", region="cn", fetcher=raise_coverage),
            SourceCandidate(vendor="eastmoney", region="cn", fetcher=lambda: _sample_df("em")),
        ],
    )
    assert res.source == "eastmoney"
    assert res.fallback_from == "sina"
    assert router.is_in_cooldown("sina") is False

    # 所有源都失败且至少出现过 CoverageError 时，最终重抛 CoverageError
    def fail_hard() -> pd.DataFrame:
        raise ConnectionError("429")

    with pytest.raises(CoverageError, match="补数"):
        router.fetch(
            "stock_min",
            [
                SourceCandidate(vendor="sina", region="cn", fetcher=raise_coverage),
                SourceCandidate(vendor="eastmoney", region="cn", fetcher=fail_hard),
            ],
        )
    assert router.is_in_cooldown("sina") is False
    assert router.is_in_cooldown("eastmoney") is True


def test_schema_drift_triggers_cooldown_and_failover() -> None:
    clock = FakeClock(4000.0)
    router = SourceRouter(RoutingConfig(), clock=clock)

    def drift_fetcher() -> pd.DataFrame:
        raise SchemaDriftError("缺少必需列 ['close']")

    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="akshare_em", region="cn", fetcher=drift_fetcher),
            SourceCandidate(vendor="baostock", region="cn", fetcher=lambda: _sample_df("bs")),
        ],
    )
    assert res.source == "baostock"
    assert res.fallback_from == "akshare_em"
    assert router.is_in_cooldown("akshare_em") is True


def test_session_region_preference_after_two_hard_failures_in_other_region() -> None:
    clock = FakeClock(5000.0)
    router = SourceRouter(RoutingConfig(cooldown_steps=[180, 600, 1800]), clock=clock)

    def fail_hard() -> pd.DataFrame:
        raise ConnectionError("network unreachable")

    # 仅 1 个 cn 厂商硬故障时，不应触发区域偏好
    router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="cn_1", region="cn", fetcher=fail_hard),
            SourceCandidate(vendor="us_1", region="overseas", fetcher=lambda: _sample_df("us1")),
        ],
    )

    # 推进冷却使 cn_1 恢复，但再让 cn_1 与 cn_2 连续硬故障（共 2 个 cn 厂商）
    clock.advance(200.0)
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="cn_1", region="cn", fetcher=fail_hard),
            SourceCandidate(vendor="cn_2", region="cn", fetcher=fail_hard),
            SourceCandidate(vendor="us_1", region="overseas", fetcher=lambda: _sample_df("us1")),
        ],
    )
    assert res.source == "us_1"

    # 即使之后 cn_3 从未失败过，因为会话偏好已切为 overseas，us_1 应排在 cn_3 前面
    called: list[str] = []

    def cn3() -> pd.DataFrame:
        called.append("cn_3")
        return _sample_df("cn3")

    def us1() -> pd.DataFrame:
        called.append("us_1")
        return _sample_df("us1")

    res_next = router.fetch(
        "etf_daily",
        [
            SourceCandidate(vendor="cn_3", region="cn", fetcher=cn3),
            SourceCandidate(vendor="us_1", region="overseas", fetcher=us1),
        ],
    )
    assert called == ["us_1"]
    assert res_next.source == "us_1"

    # reset() 清空健康表与区域偏好
    router.reset()
    called.clear()
    res_reset = router.fetch(
        "etf_daily",
        [
            SourceCandidate(vendor="cn_3", region="cn", fetcher=cn3),
            SourceCandidate(vendor="us_1", region="overseas", fetcher=us1),
        ],
    )
    assert called == ["cn_3"]
    assert res_reset.source == "cn_3"


def test_disabled_sources_respected() -> None:
    router = SourceRouter(RoutingConfig(disabled_sources=["akshare_em", "baostock"]))
    called: list[str] = []

    def make_fetcher(name: str):
        def _fn() -> pd.DataFrame:
            called.append(name)
            return _sample_df(name)

        return _fn

    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="akshare_em", region="cn", fetcher=make_fetcher("akshare_em")),
            SourceCandidate(vendor="baostock", region="cn", fetcher=make_fetcher("baostock")),
            SourceCandidate(vendor="yfinance", region="overseas", fetcher=make_fetcher("yfinance")),
        ],
    )
    assert called == ["yfinance"]
    assert res.source == "yfinance"
    assert res.fallback_from is None


def test_classify_error_rules() -> None:
    assert classify_error(CoverageError("depth")) == "coverage"
    assert classify_error(BusinessInputError("bad param")) == "business"
    assert classify_error(EmptySourceError("empty")) == "empty"
    assert classify_error(LocalQuotaFullError("busy")) == "local_busy"
    assert classify_error(UpstreamRateLimitError("429")) == "hard"
    assert classify_error(SchemaDriftError("col missing")) == "hard"
    assert classify_error(TimeoutError("t")) == "hard"
    assert classify_error(FuturesTimeoutError("ft")) == "hard"
    assert classify_error(ConnectionError("conn")) == "hard"
    assert classify_error(OSError("os")) == "hard"
    assert classify_error(requests.RequestException("req")) == "hard"
    assert classify_error(ValueError("HTTP 429 Too Many Requests")) == "hard"
    assert classify_error(ValueError("upstream 502 proxy error")) == "hard"
    assert classify_error(ValueError("No data found for symbol")) == "empty"
    assert classify_error(ValueError("接口返回空表")) == "empty"
    assert classify_error(RuntimeError("unexpected failure")) == "hard"


def test_fetch_with_timeout() -> None:
    router = SourceRouter(RoutingConfig(timeout_seconds=0.05))

    def slow_fetcher() -> pd.DataFrame:
        time.sleep(0.3)
        return _sample_df("slow")

    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="slow_src", region="cn", fetcher=slow_fetcher),
            SourceCandidate(vendor="fast_src", region="cn", fetcher=lambda: _sample_df("fast")),
        ],
        use_timeout=True,
    )
    assert res.source == "fast_src"
    assert router.is_in_cooldown("slow_src") is True


def test_get_router_singleton() -> None:
    r1 = get_router()
    r2 = get_router()
    assert r1 is r2


def test_half_open_cross_region_probe_updates_preferred_region() -> None:
    clock = FakeClock(6000.0)
    router = SourceRouter(RoutingConfig(cooldown_steps=[180, 600, 1800]), clock=clock)

    # 先让 cn_1 冷却 600s（两次失败）
    def fail_cn() -> pd.DataFrame:
        raise ConnectionError("cn down")

    def fail_us() -> pd.DataFrame:
        raise ConnectionError("us down")

    router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="cn_1", region="cn", fetcher=fail_cn),
            SourceCandidate(vendor="us_1", region="overseas", fetcher=lambda: _sample_df("us")),
        ],
    )
    clock.advance(180.0)
    with pytest.raises(ValueError):
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="cn_1", region="cn", fetcher=fail_cn),
                SourceCandidate(vendor="us_1", region="overseas", fetcher=fail_us),
            ],
        )

    # 此时 cn_1 剩 600s，us_1 剩 180s -> Half-Open 探测跨区域选中 us_1 并成功
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="cn_1", region="cn", fetcher=lambda: _sample_df("cn")),
            SourceCandidate(vendor="us_1", region="overseas", fetcher=lambda: _sample_df("us_ok")),
        ],
    )
    assert res.source == "us_1"

    # 跨区域探测成功后，后续查询即使 cn_2 健康，也应将 overseas 排前
    called: list[str] = []
    res2 = router.fetch(
        "etf_daily",
        [
            SourceCandidate(vendor="cn_2", region="cn", fetcher=lambda: (called.append("cn_2"), _sample_df("cn2"))[1]),
            SourceCandidate(vendor="us_1", region="overseas", fetcher=lambda: (called.append("us_1"), _sample_df("us1"))[1]),
        ],
    )
    assert called == ["us_1"]
    assert res2.source == "us_1"


def test_all_disabled_sources_raises_value_error() -> None:
    router = SourceRouter(RoutingConfig(disabled_sources=["a", "b"]))
    with pytest.raises(ValueError, match="均失败"):
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="a", region="cn", fetcher=lambda: _sample_df("a")),
                SourceCandidate(vendor="b", region="overseas", fetcher=lambda: _sample_df("b")),
            ],
        )


def test_router_enforces_timeout_by_default_and_switches_to_backup() -> None:
    router = SourceRouter(RoutingConfig(timeout_seconds=0.05))

    def slow_fetcher() -> pd.DataFrame:
        time.sleep(0.25)
        return _sample_df("slow")

    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="slow_src", region="cn", fetcher=slow_fetcher),
            SourceCandidate(vendor="fast_src", region="cn", fetcher=lambda: _sample_df("fast")),
        ],
    )
    assert res.source == "fast_src"
    assert res.fallback_from == "slow_src"
    assert router.is_in_cooldown("slow_src") is True


def test_router_no_akshare_data_does_not_cool_sina_for_other_datasets() -> None:
    router = SourceRouter(RoutingConfig())

    def raise_no_akshare() -> pd.DataFrame:
        raise ValueError("No akshare data for XYZ")

    res1 = router.fetch(
        "us_daily",
        [
            SourceCandidate(vendor="sina", region="cn", fetcher=raise_no_akshare),
            SourceCandidate(vendor="eastmoney", region="cn", fetcher=lambda: _sample_df("em")),
        ],
    )
    assert res1.source == "eastmoney"
    assert res1.fallback_from == "sina"
    assert router.is_in_cooldown("sina") is False

    res2 = router.fetch(
        "etf_daily",
        [
            SourceCandidate(vendor="sina", region="cn", fetcher=lambda: _sample_df("sina_ok")),
            SourceCandidate(vendor="eastmoney", region="cn", fetcher=lambda: _sample_df("em")),
        ],
    )
    assert res2.source == "sina"
    assert res2.fallback_from is None


def test_router_half_open_probe_throttled_under_all_cooldown() -> None:
    clock = FakeClock(7000.0)
    # cooldown_steps=[180, 600, 1800] -> probe_interval = min(15.0, 180/2) = 15.0s
    router = SourceRouter(RoutingConfig(cooldown_steps=[180, 600, 1800]), clock=clock)

    calls_a = 0
    calls_b = 0

    def fail_a() -> pd.DataFrame:
        nonlocal calls_a
        calls_a += 1
        raise ConnectionError("a down")

    def fail_b() -> pd.DataFrame:
        nonlocal calls_b
        calls_b += 1
        raise ConnectionError("b down")

    # 先让 a 连续硬故障 3 次进入 1800s 冷却（b 期间正常）
    router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="a", region="cn", fetcher=fail_a),
            SourceCandidate(vendor="b", region="cn", fetcher=lambda: _sample_df("b")),
        ],
    )
    clock.advance(180.0)
    router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="a", region="cn", fetcher=fail_a),
            SourceCandidate(vendor="b", region="cn", fetcher=lambda: _sample_df("b")),
        ],
    )
    clock.advance(600.0)
    # 第 3 次 a 失败 (1800s)，同时 b 也首次失败 (180s) -> 进入全灭冷却
    with pytest.raises(ValueError):
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="a", region="cn", fetcher=fail_a),
                SourceCandidate(vendor="b", region="cn", fetcher=fail_b),
            ],
        )
    assert calls_a == 3
    assert calls_b == 1

    # 第 1 次全灭请求：挑剩余冷却最短的 b 探测 1 次并失败（b 冷却升至 600s，仍短于 a 的 1800s）
    clock.advance(1.0)
    with pytest.raises(ValueError):
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="a", region="cn", fetcher=fail_a),
                SourceCandidate(vendor="b", region="cn", fetcher=fail_b),
            ],
        )
    assert calls_b == 2
    assert calls_a == 3

    # 紧接着（仅推进 5s，未过 15s 节流间隔）的第 2 次请求：0 次调用上游，直接快速失败
    clock.advance(5.0)
    with pytest.raises(ValueError, match="冷却且探测节流中"):
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="a", region="cn", fetcher=fail_a),
                SourceCandidate(vendor="b", region="cn", fetcher=fail_b),
            ],
        )
    assert calls_b == 2
    assert calls_a == 3

    # 推进时间超过 15s 节流间隔后，才允许再次探测
    clock.advance(11.0)
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate(vendor="a", region="cn", fetcher=lambda: _sample_df("a_ok")),
            SourceCandidate(vendor="b", region="cn", fetcher=lambda: _sample_df("b_ok")),
        ],
    )
    assert res.source == "b"


def test_yahoo_empty_dataframe_switches_without_cooling_yahoo(monkeypatch) -> None:
    from local_datasource.providers import common

    monkeypatch.setattr(common.yf, "download", lambda *a, **kw: pd.DataFrame())

    router = SourceRouter(RoutingConfig())
    res = router.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="yahoo",
                region="overseas",
                fetcher=lambda: common.fetch_yahoo_daily("INVALID", "2026-01-01", "2026-01-10", ["date", "close"]),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: _sample_df("stooq")),
        ],
    )
    assert res.source == "stooq"
    assert res.fallback_from == "yahoo"
    assert router.is_in_cooldown("yahoo") is False


def test_router_in_flight_limit_rejects_excess_concurrent_requests() -> None:
    import threading

    clock = FakeClock(8000.0)
    router = SourceRouter(RoutingConfig(timeout_seconds=0.05, cooldown_steps=[180]), clock=clock, max_in_flight=2)

    started = threading.Event()
    release = threading.Event()
    slow_calls = 0
    call_lock = threading.Lock()

    def stuck_fetcher() -> pd.DataFrame:
        nonlocal slow_calls
        with call_lock:
            slow_calls += 1
            if slow_calls >= 2:
                started.set()
        release.wait(timeout=2.0)
        return _sample_df("slow")

    try:
        # 第 1 次超时但未冷却（推进时钟绕过冷却，模拟并发/半开期间仍有在途慢线程）
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="slow_src", region="cn", fetcher=stuck_fetcher),
                SourceCandidate(vendor="fast_src", region="cn", fetcher=lambda: _sample_df("fast1")),
            ],
        )
        clock.advance(200.0)  # 冷却到期，但第 1 个慢线程仍在途

        # 第 2 次再次占用第 2 个在途配额
        router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="slow_src", region="cn", fetcher=stuck_fetcher),
                SourceCandidate(vendor="fast_src", region="cn", fetcher=lambda: _sample_df("fast2")),
            ],
        )
        assert started.wait(timeout=1.0)
        clock.advance(200.0)  # 冷却再次到期

        # 第 3 次时已有 2 个在途请求未退出：应直接被 max_in_flight 拦截并快速切源，不再调用 stuck_fetcher
        t0 = time.monotonic()
        res3 = router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="slow_src", region="cn", fetcher=stuck_fetcher),
                SourceCandidate(vendor="fast_src", region="cn", fetcher=lambda: _sample_df("fast3")),
            ],
        )
        elapsed = time.monotonic() - t0
        assert res3.source == "fast_src"
        assert slow_calls == 2
        assert elapsed < 0.04
        assert router.is_in_cooldown("slow_src") is False
    finally:
        release.set()


def test_local_quota_full_switches_without_cooling_healthy_vendor() -> None:
    import threading

    clock = FakeClock(9000.0)
    router = SourceRouter(RoutingConfig(timeout_seconds=5.0, cooldown_steps=[180]), clock=clock, max_in_flight=2)

    entered = 0
    both_entered = threading.Event()
    release = threading.Event()
    lock = threading.Lock()

    def healthy_slow_sina() -> pd.DataFrame:
        nonlocal entered
        with lock:
            entered += 1
            if entered >= 2:
                both_entered.set()
        release.wait(timeout=2.0)
        return _sample_df("sina")

    results: list[FetchResult] = []
    errors: list[Exception] = []

    def worker() -> None:
        try:
            res = router.fetch(
                "stock_daily",
                [
                    SourceCandidate(vendor="sina", region="cn", fetcher=healthy_slow_sina),
                    SourceCandidate(vendor="eastmoney", region="cn", fetcher=lambda: _sample_df("em")),
                ],
            )
            results.append(res)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    try:
        for t in threads:
            t.start()
        assert both_entered.wait(timeout=1.0)

        # 两笔健康请求占满 sina 配额，第 3 笔请求自动切到 eastmoney，且绝不冷却健康的 sina
        res3 = router.fetch(
            "stock_daily",
            [
                SourceCandidate(vendor="sina", region="cn", fetcher=healthy_slow_sina),
                SourceCandidate(vendor="eastmoney", region="cn", fetcher=lambda: _sample_df("em_fb")),
            ],
        )
        assert res3.source == "eastmoney"
        assert res3.fallback_from == "sina"
        assert router.is_in_cooldown("sina") is False
    finally:
        release.set()
        for t in threads:
            t.join(timeout=2.0)

    assert not errors
    assert len(results) == 2
    assert router.is_in_cooldown("sina") is False


def test_yahoo_swallowed_rate_limit_in_shared_errors_triggers_cooldown(monkeypatch) -> None:
    from yfinance import shared
    from local_datasource.providers import common

    errors_dict: dict[str, str] = {}
    monkeypatch.setattr(shared, "_ERRORS", errors_dict, raising=False)

    def fake_download_rate_limited(ticker, **kwargs):
        errors_dict[ticker] = "YFRateLimitError('Too Many Requests')"
        return pd.DataFrame()

    monkeypatch.setattr(common.yf, "download", fake_download_rate_limited)

    router = SourceRouter(RoutingConfig(cooldown_steps=[180]))
    res = router.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="yahoo",
                region="overseas",
                fetcher=lambda: common.fetch_yahoo_daily("AAPL", "2026-01-01", "2026-01-10", ["date", "close"]),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: _sample_df("stooq")),
        ],
    )
    assert res.source == "stooq"
    assert res.fallback_from == "yahoo"
    assert router.is_in_cooldown("yahoo") is True

    # 对照验证：普通空表（_ERRORS 为空或 YFPricesMissingError）→ 抛 EmptySourceError，不冷却 yahoo
    router2 = SourceRouter(RoutingConfig(cooldown_steps=[180]))

    def fake_download_missing(ticker, **kwargs):
        errors_dict[ticker] = "YFPricesMissingError('possibly delisted')"
        return pd.DataFrame()

    monkeypatch.setattr(common.yf, "download", fake_download_missing)
    res2 = router2.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="yahoo",
                region="overseas",
                fetcher=lambda: common.fetch_yahoo_daily("UNKNOWN", "2026-01-01", "2026-01-10", ["date", "close"]),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: _sample_df("stooq")),
        ],
    )
    assert res2.source == "stooq"
    assert router2.is_in_cooldown("yahoo") is False


def test_real_yfinance_download_ctx_errors_rate_limit_vs_empty(monkeypatch):
    """不 mock yf.download，只 mock yf.Ticker.history：验证真实 yfinance 1.8.0 ctx.errors 限流捕获与空表对照。"""
    import yfinance as yf
    from yfinance.exceptions import YFRateLimitError
    from local_datasource.providers import common

    # 用例 A：Ticker.history 抛出 YFRateLimitError() → 经真实 _download_impl(ctx, ...) 捕获 ctx.errors → 抛 UpstreamRateLimitError 且冷却 yahoo
    def fake_history_rate_limit(self, *args, **kwargs):
        raise YFRateLimitError()

    monkeypatch.setattr(yf.Ticker, "history", fake_history_rate_limit)
    with pytest.raises(common.UpstreamRateLimitError, match="限流"):
        common.fetch_yahoo_daily("AAPL", "2026-01-01", "2026-01-10", ["date", "close"])

    router_a = SourceRouter(RoutingConfig(cooldown_steps=[180]))
    res_a = router_a.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="yahoo",
                region="overseas",
                fetcher=lambda: common.fetch_yahoo_daily("AAPL", "2026-01-01", "2026-01-10", ["date", "close"]),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: _sample_df("stooq")),
        ],
    )
    assert res_a.source == "stooq"
    assert res_a.fallback_from == "yahoo"
    assert router_a.is_in_cooldown("yahoo") is True

    # 用例 B：Ticker.history 返回空 DataFrame → 切到备源且不冷却 yahoo
    monkeypatch.setattr(yf.Ticker, "history", lambda self, *a, **kw: pd.DataFrame())
    router_b = SourceRouter(RoutingConfig(cooldown_steps=[180]))
    res_b = router_b.fetch(
        "us_daily",
        [
            SourceCandidate(
                vendor="yahoo",
                region="overseas",
                fetcher=lambda: common.fetch_yahoo_daily("EMPTYTEST", "2026-01-01", "2026-01-10", ["date", "close"]),
            ),
            SourceCandidate(vendor="stooq", region="overseas", fetcher=lambda: _sample_df("stooq")),
        ],
    )
    assert res_b.source == "stooq"
    assert res_b.fallback_from == "yahoo"
    assert router_b.is_in_cooldown("yahoo") is False



def test_router_attribute_error_switches_without_cooling_vendor() -> None:
    from local_datasource.providers.ak_compat import AkshareCompatError

    clock = FakeClock(1000.0)
    router = SourceRouter(RoutingConfig(timeout_seconds=5.0, cooldown_steps=[180]), clock=clock)
    res = router.fetch(
        "futures_min",
        [
            SourceCandidate(
                vendor="sina",
                region="cn",
                fetcher=lambda: (_ for _ in ()).throw(AkshareCompatError("missing attr")),
            ),
            SourceCandidate(vendor="eastmoney", region="cn", fetcher=lambda: _sample_df("em")),
        ],
    )
    assert res.source == "eastmoney"
    assert res.fallback_from == "sina"
    assert router.is_in_cooldown("sina") is False


def test_router_stale_slot_reclaimed_prevents_permanent_deadlock() -> None:
    import threading

    clock = FakeClock(2000.0)
    router = SourceRouter(
        RoutingConfig(timeout_seconds=0.05, cooldown_steps=[0]),
        clock=clock,
        max_in_flight=1,
        stale_slot_seconds=0.08,
    )
    release = threading.Event()
    try:
        res1 = router.fetch(
            "stock_daily",
            [
                SourceCandidate(
                    vendor="hung",
                    region="cn",
                    fetcher=lambda: (release.wait(timeout=1.0), _sample_df("hung"))[1],
                ),
                SourceCandidate(vendor="ok", region="cn", fetcher=lambda: _sample_df("ok")),
            ],
        )
        assert res1.source == "ok"
        time.sleep(0.1)
        # 超过 stale_slot_seconds 后旧卡死槽位被回收，不永久 LocalQuotaFullError
        res2 = router.fetch(
            "stock_daily",
            [SourceCandidate(vendor="hung", region="cn", fetcher=lambda: _sample_df("recovered"))],
        )
        assert res2.source == "hung"
    finally:
        release.set()


def test_router_allow_partial_picks_widest_coverage() -> None:
    from local_datasource.providers.common import CoverageError

    router = SourceRouter(RoutingConfig(timeout_seconds=5.0, cooldown_steps=[180]))
    narrow = pd.DataFrame({"date": ["2026-12-24", "2026-12-25"], "close": [1.0, 2.0]})
    wide = pd.DataFrame({
        "date": ["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25"],
        "close": [1.0, 2.0, 3.0, 4.0],
    })
    res = router.fetch(
        "stock_min",
        [
            SourceCandidate(
                vendor="tx",
                region="cn",
                fetcher=lambda: (_ for _ in ()).throw(
                    CoverageError("仅覆盖 2026-12-24 至 2026-12-25，请补数", partial_df=narrow, coverage_range="2026-12-24 ~ 2026-12-25")
                ),
            ),
            SourceCandidate(
                vendor="sina",
                region="cn",
                fetcher=lambda: (_ for _ in ()).throw(
                    CoverageError("仅覆盖 2026-12-22 至 2026-12-25，请补数", partial_df=wide, coverage_range="2026-12-22 ~ 2026-12-25")
                ),
            ),
        ],
        allow_partial=True,
    )
    assert res.source == "sina"
    assert len(res.df) == 4
    assert res.warning is not None and "partial coverage" in res.warning


def test_router_explicit_source_override_and_invalid_rejected() -> None:
    router = SourceRouter(RoutingConfig(timeout_seconds=5.0, cooldown_steps=[180]))
    called = []
    cands = [
        SourceCandidate(vendor="tencent", region="cn", fetcher=lambda: (called.append("tx"), _sample_df("tx"))[1]),
        SourceCandidate(vendor="baostock", region="cn", fetcher=lambda: (called.append("bs"), _sample_df("bs"))[1]),
    ]
    res = router.fetch("stock_daily", cands, source="baostock")
    assert res.source == "baostock"
    assert called == ["bs"]
    with pytest.raises(BusinessInputError, match="Unsupported source"):
        router.fetch("stock_daily", cands, source="nonexistent")


def test_router_candidate_use_timeout_false_bypasses_router_timeout() -> None:
    router = SourceRouter(RoutingConfig(timeout_seconds=0.05, cooldown_steps=[180]))

    def slightly_slow() -> pd.DataFrame:
        time.sleep(0.12)
        return _sample_df("bs")

    res = router.fetch(
        "stock_min",
        [SourceCandidate(vendor="baostock", region="cn", fetcher=slightly_slow, use_timeout=False)],
        use_timeout=True,
    )
    assert res.source == "baostock"
