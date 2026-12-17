# Multi-Source Routing, Canonical Schema & Pre-Flight Guard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a zero-key multi-source failover & vendor-level circuit-breaker routing layer, a canonical dataset schema with direct/transform mappings, pre-flight high-frequency guards, and wire all trading-data providers in `local-datasource` with multi-source domestic + overseas redundancy.

**Architecture:** Introduce three focused modules under `src/local_datasource/providers/`: `schema.py` (canonical dataset schemas, direct/transform mappers, cross-source symbol normalization, and pre-flight minute-span guards), `router.py` (in-memory process-wide vendor health registry, 3-way error classifier, exponential backoff cooldown, half-open probe, and lightweight session region priority hint), and `sources.py` (zero-key adapters for Tencent HTTP, Sohu HTTP, Stooq CSV, and lazy-imported Baostock). Existing providers declare candidate channels and pass results through `schema.py` and `format_csv_output(..., source_label=...)` without breaking any of the 17 MCP tool names, required schemas, or downstream CSV column contracts.

**Tech Stack:** Python 3.11.5+, `akshare>=1.20.74`, `yfinance>=1.0.0`, `requests`, `pandas`, `pyyaml`, `baostock` (lazy-imported fallback), `pytest`, `uv`.

---

## File Map

| Action | File Path | Responsibility |
| :--- | :--- | :--- |
| Modify | `src/local_datasource/config.py` | Add optional `RoutingConfig` (`disabled_sources`, `cooldown_steps`, `timeout_seconds`) |
| Modify | `config.yaml` | Document commented optional `routing:` defaults |
| Modify | `src/local_datasource/formatters.py` | Add optional `source_label: str \| None = None` compact suffix on `Rows:` line |
| Create | `src/local_datasource/providers/schema.py` | Canonical schemas, direct/transform mappers, missing-column drift error, symbol converters, pre-flight minute guard |
| Create | `src/local_datasource/providers/router.py` | `SourceRouter`, `VendorHealthRegistry`, error classifier, backoff cooldown, half-open probe, session region hint |
| Create | `src/local_datasource/providers/sources.py` | Free no-key fetchers: Tencent HTTP (`ifzq.gtimg.cn`), Sohu HTTP (`q.stock.sohu.com`), Stooq CSV, lazy Baostock |
| Modify | `pyproject.toml` | Add lightweight `baostock>=0.8.9` dependency |
| Modify | `src/local_datasource/providers/stock.py` | Wire A/HK/US daily (7/5/5 sources), A-min (4 sources), `resolve_stock_code` (2 sources) |
| Modify | `src/local_datasource/providers/yahoo.py` | Wire `query_yfinance` daily (5 sources US, 2-3 foreign) + pre-flight guard |
| Modify | `src/local_datasource/providers/etf.py` | Wire `query_etf` daily (5 sources) & min (3 sources) + pre-flight guard |
| Modify | `src/local_datasource/providers/index.py` | Wire `query_index` HS daily (7 sources), HS min (3 sources), CSIndex daily (2 sources) |
| Modify | `src/local_datasource/providers/futures.py` | Wire `query_futures` daily (2 sources) + min pre-flight guard |
| Modify | `src/local_datasource/providers/convertible_bond.py` | Wire `overview` (2 sources EM→THS) + min pre-flight guard |
| Modify | `src/local_datasource/providers/fx.py` | Wire `usdcnh` / `cross` (2 sources Yahoo↔Stooq) |
| Modify | `src/local_datasource/providers/global_rates.py` | Wire `dxy` (3 sources EM→Yahoo→Stooq) & `vix` (2 sources CBOE→Yahoo) through `SourceRouter` |
| Modify | `SKILL.md` & `src/local_datasource/server.py` | Add natural-language → default frequency derivation guidance |
| Create | `tests/test_schema.py`, `tests/test_router.py`, `tests/test_sources.py` | Offline TDD unit tests for new core modules |
| Modify | `tests/test_config.py`, `tests/test_formatters.py`, `tests/test_stock.py`, `tests/test_yahoo.py`, `tests/test_etf.py`, `tests/test_index.py`, `tests/test_futures.py`, `tests/test_convertible_bond.py`, `tests/test_fx.py`, `tests/test_global_rates.py` | Offline multi-source fallback & guard tests |

---

### Task 1: Add Optional `RoutingConfig` to `config.py` and `config.yaml`

**Files:**
- Modify: `src/local_datasource/config.py:16-62`
- Modify: `config.yaml:1-13`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing test in `tests/test_config.py`**

Append to `tests/test_config.py`:

```python
def test_routing_config_defaults():
    cfg = _merge_defaults({})
    assert cfg.routing.disabled_sources == []
    assert cfg.routing.cooldown_steps == [180, 600, 1800]
    assert cfg.routing.timeout_seconds == 15.0


def test_routing_config_loaded_from_yaml(tmp_path):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "routing:\n"
        "  disabled_sources: [eastmoney]\n"
        "  cooldown_steps: [60, 300]\n"
        "  timeout_seconds: 10.0\n",
        encoding="utf-8",
    )
    cfg = load_config(str(cfg_file))
    assert cfg.routing.disabled_sources == ["eastmoney"]
    assert cfg.routing.cooldown_steps == [60, 300]
    assert cfg.routing.timeout_seconds == 10.0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_config.py -v`
Expected: FAIL with `AttributeError: 'Config' object has no attribute 'routing'`

- [ ] **Step 3: Implement `RoutingConfig` in `src/local_datasource/config.py` and document in `config.yaml`**

In `src/local_datasource/config.py`, add `RoutingConfig` and wire into `Config` and `_merge_defaults`:

```python
@dataclass
class RoutingConfig:
    """多源路由与熔断参数（零配置即可使用内置默认值）。"""
    disabled_sources: list[str] = field(default_factory=list)
    cooldown_steps: list[int] = field(default_factory=lambda: [180, 600, 1800])
    timeout_seconds: float = 15.0


@dataclass
class Config:
    """全局配置对象。"""
    providers: ProvidersConfig = field(default_factory=ProvidersConfig)
    cache: CacheConfig = field(default_factory=CacheConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    routing: RoutingConfig = field(default_factory=RoutingConfig)


def _merge_defaults(data: dict[str, Any]) -> Config:
    """用用户配置覆盖默认值，返回完整的 Config 对象。"""
    yahoo = YahooConfig(**data.get("providers", {}).get("yahoo", {}))
    cache = CacheConfig(**(data.get("cache") or {}))
    output = OutputConfig(**(data.get("output") or {}))
    routing = RoutingConfig(**(data.get("routing") or {}))
    return Config(
        providers=ProvidersConfig(yahoo=yahoo),
        cache=cache,
        output=output,
        routing=routing,
    )
```

Append commented example to `config.yaml`:

```yaml
# 可选：多源路由与熔断参数（不配置时全部使用内置默认值）。
# routing:
#   disabled_sources: []             # 按需禁用指定上游厂商，如 [eastmoney]
#   cooldown_steps: [180, 600, 1800] # 连续硬故障冷却阶梯（秒）
#   timeout_seconds: 15.0            # 单次上游请求超时保护（秒）
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_config.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/config.py config.yaml tests/test_config.py
git commit -m "feat(config): add optional RoutingConfig for multi-source failover"
```

---

### Task 2: Add Token-Efficient `source_label` to `format_csv_output`

**Files:**
- Modify: `src/local_datasource/formatters.py:26-50`
- Test: `tests/test_formatters.py`

- [ ] **Step 1: Write the failing test in `tests/test_formatters.py`**

Append to `tests/test_formatters.py`:

```python
def test_format_csv_output_with_source_label(tmp_path):
    df = pd.DataFrame({"date": ["2026-01-01"], "close": [100.0]})
    out = str(tmp_path / "src.csv")
    _, summary = format_csv_output(df, out, source_label="yahoo (fallback, adj≈qfq)")
    assert "Rows: 1, Columns: 2, Source: yahoo (fallback, adj≈qfq)" in summary


def test_format_csv_output_without_source_label_unchanged(tmp_path):
    df = pd.DataFrame({"date": ["2026-01-01"], "close": [100.0]})
    out = str(tmp_path / "nosrc.csv")
    _, summary = format_csv_output(df, out)
    assert "Source:" not in summary
    assert "Rows: 1, Columns: 2\n" in summary
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_formatters.py -v`
Expected: FAIL with `TypeError: format_csv_output() got an unexpected keyword argument 'source_label'`

- [ ] **Step 3: Update `format_csv_output` in `src/local_datasource/formatters.py`**

```python
def format_csv_output(
    df: pd.DataFrame,
    file_path: str,
    preview_rows: int = 5,
    source_label: str | None = None,
) -> tuple[str, str]:
    path = Path(file_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8-sig")

    effective_preview = len(df) if (preview_rows == 5 and len(df) <= 20 and len(df.columns) <= 12) else preview_rows
    preview_df = df.head(effective_preview)
    preview = preview_df.to_csv(index=False, encoding="utf-8-sig").strip()

    date_range = _extract_date_range(df)
    range_line = f"\nDate range: {date_range}" if date_range else ""
    source_suffix = f", Source: {source_label}" if source_label else ""
    summary = (
        f"CSV written to {file_path}\n"
        f"Rows: {len(df)}, Columns: {len(df.columns)}{source_suffix}{range_line}\n"
        f"Preview:\n{preview}"
    )
    return file_path, summary
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_formatters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/formatters.py tests/test_formatters.py
git commit -m "feat(formatters): support compact Source label in CSV summary"
```

---

### Task 3: Create `providers/schema.py` — Canonical Schemas, Direct/Transform Mappers & Pre-Flight Guard

**Files:**
- Create: `src/local_datasource/providers/schema.py`
- Create: `tests/test_schema.py`

- [ ] **Step 1: Write failing tests in `tests/test_schema.py`**

Create `tests/test_schema.py`:

```python
import pandas as pd
import pytest

from local_datasource.providers.schema import (
    SchemaDriftError,
    adjust_ohlc_by_adj_close,
    guard_preflight_minute_span,
    map_direct,
    map_transform,
    scale_volume_lots_to_shares,
    to_baostock_symbol,
    to_stooq_symbol,
    to_yahoo_symbol,
)


def test_map_direct_renames_orders_and_filters():
    raw = pd.DataFrame({
        "日期": ["2026-01-03", "2026-01-01", "2026-01-02"],
        "开盘": [12.0, 10.0, 11.0],
        "最高": [13.0, 11.0, 12.0],
        "最低": [11.5, 9.5, 10.5],
        "收盘": [12.5, 10.5, 11.5],
        "成交量": [300, 100, 200],
        "成交额": [3600, 1000, 2200],
    })
    rename = {"日期": "date", "开盘": "open", "最高": "high", "最低": "low", "收盘": "close", "成交量": "volume", "成交额": "amount"}
    out = map_direct(raw, "stock_daily", rename=rename, start_date="2026-01-01", end_date="2026-01-02")
    assert list(out.columns[:6]) == ["date", "open", "high", "low", "close", "volume"]
    assert "amount" in out.columns
    assert list(out["date"]) == ["2026-01-01", "2026-01-02"]


def test_map_direct_raises_schema_drift_on_missing_required_col():
    raw = pd.DataFrame({"date": ["2026-01-01"], "close": [10.0]})
    with pytest.raises(SchemaDriftError, match="stock_daily"):
        map_direct(raw, "stock_daily")


def test_map_transform_scales_lots_to_shares():
    raw = pd.DataFrame({
        "日期": ["2026-01-02"],
        "开盘": [10.0],
        "最高": [11.0],
        "最低": [9.5],
        "收盘": [10.5],
        "成交量": [15],
    })
    rename = {"日期": "date", "开盘": "open", "最高": "high", "最低": "low", "收盘": "close", "成交量": "volume"}
    out = map_transform(
        raw,
        "stock_daily",
        rename=rename,
        transforms=[scale_volume_lots_to_shares],
    )
    assert out["volume"].iloc[0] == 1500


def test_adjust_ohlc_by_adj_close_scales_prices():
    df = pd.DataFrame({
        "date": ["2026-01-01"],
        "open": [100.0],
        "high": [110.0],
        "low": [90.0],
        "close": [100.0],
        "adj close": [50.0],
        "volume": [1000],
    })
    out = adjust_ohlc_by_adj_close(df)
    assert out["open"].iloc[0] == pytest.approx(50.0)
    assert out["high"].iloc[0] == pytest.approx(55.0)
    assert out["low"].iloc[0] == pytest.approx(45.0)
    assert out["close"].iloc[0] == pytest.approx(50.0)


def test_preflight_minute_span_allows_within_limit_and_blocks_excess():
    guard_preflight_minute_span("1", "2026-01-01", "2026-01-10")
    guard_preflight_minute_span("5", "2026-01-01", "2026-03-01")
    guard_preflight_minute_span("60", "2026-01-01", "2026-06-01")

    with pytest.raises(ValueError, match="daily"):
        guard_preflight_minute_span("1", "2025-01-01", "2026-01-01")
    with pytest.raises(ValueError, match="align_series"):
        guard_preflight_minute_span("5", "2025-01-01", "2026-01-01")
    with pytest.raises(ValueError, match="Wind"):
        guard_preflight_minute_span("60", "2020-01-01", "2026-01-01")


def test_symbol_converters():
    assert to_yahoo_symbol("sh600519", "a") == "600519.SS"
    assert to_yahoo_symbol("sz000001", "a") == "000001.SZ"
    assert to_yahoo_symbol("00700", "hk") == "0700.HK"
    assert to_yahoo_symbol("aapl", "us") == "AAPL"
    assert to_stooq_symbol("sh600519", "a") == "600519.cn"
    assert to_stooq_symbol("00700", "hk") == "700.hk"
    assert to_stooq_symbol("AAPL", "us") == "aapl.us"
    assert to_baostock_symbol("sh600519") == "sh.600519"
    assert to_baostock_symbol("sz000001") == "sz.000001"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_schema.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'local_datasource.providers.schema'`

- [ ] **Step 3: Implement `src/local_datasource/providers/schema.py`**

Create `src/local_datasource/providers/schema.py`:

```python
"""内部数据集口径大表、直接/转换映射层与高频前置防拉爆护栏。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

import pandas as pd

from local_datasource.providers.common import filter_by_date, filter_by_datetime


class SchemaDriftError(ValueError):
    """上游返回数据缺少内部口径大表的必选核心列（路由器按硬故障切源）。"""


@dataclass(frozen=True)
class DatasetSchema:
    name: str
    required_columns: tuple[str, ...]
    time_col: str = "date"
    is_intraday: bool = False
    drop_na_cols: tuple[str, ...] = ()


CANONICAL_SCHEMAS: dict[str, DatasetSchema] = {
    "stock_daily": DatasetSchema(
        name="stock_daily",
        required_columns=("date", "open", "high", "low", "close", "volume"),
        time_col="date",
    ),
    "stock_min": DatasetSchema(
        name="stock_min",
        required_columns=("datetime", "open", "high", "low", "close", "volume"),
        time_col="datetime",
        is_intraday=True,
    ),
    "etf_daily": DatasetSchema(
        name="etf_daily",
        required_columns=("date", "open", "high", "low", "close", "volume"),
        time_col="date",
    ),
    "etf_min": DatasetSchema(
        name="etf_min",
        required_columns=("datetime", "open", "high", "low", "close", "volume"),
        time_col="datetime",
        is_intraday=True,
    ),
    "index_daily": DatasetSchema(
        name="index_daily",
        required_columns=("date", "open", "high", "low", "close", "volume"),
        time_col="date",
    ),
    "index_min": DatasetSchema(
        name="index_min",
        required_columns=("datetime", "open", "high", "low", "close", "volume"),
        time_col="datetime",
        is_intraday=True,
    ),
    "futures_daily": DatasetSchema(
        name="futures_daily",
        required_columns=("date", "open", "high", "low", "close", "volume", "hold", "settle"),
        time_col="date",
    ),
    "fx_daily": DatasetSchema(
        name="fx_daily",
        required_columns=("date", "close"),
        time_col="date",
        drop_na_cols=("close",),
    ),
    "global_index_daily": DatasetSchema(
        name="global_index_daily",
        required_columns=("date", "open", "high", "low", "close"),
        time_col="date",
        drop_na_cols=("close",),
    ),
}

# 高频前置安全上限（自然日）
_PREFLIGHT_MAX_DAYS: dict[str, int] = {
    "1": 10,
    "1m": 10,
    "5": 60,
    "5m": 60,
    "15": 60,
    "15m": 60,
    "30": 60,
    "30m": 60,
    "60": 180,
    "60m": 180,
    "1h": 180,
}

_BARS_PER_TRADING_DAY: dict[str, int] = {
    "1": 240, "1m": 240,
    "5": 48, "5m": 48,
    "15": 16, "15m": 16,
    "30": 8, "30m": 8,
    "60": 4, "60m": 4, "1h": 4,
}


def guard_preflight_minute_span(freq: str, start_date: str | None, end_date: str | None) -> None:
    """高频前置防拉爆护栏：在发起任何上游请求前拦截超长分钟跨度。"""
    if not start_date or not end_date:
        return
    key = str(freq).strip().lower()
    max_days = _PREFLIGHT_MAX_DAYS.get(key)
    if max_days is None:
        return
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    span_days = (end_dt - start_dt).days
    if span_days > max_days:
        est_bars = max(1, int(span_days * 0.7)) * _BARS_PER_TRADING_DAY.get(key, 48)
        raise ValueError(
            f"高频前置护栏拦截：请求 {freq} 分钟线跨度 {span_days} 天（{start_date}~{end_date}，"
            f"预计约 {est_bars} 条），超出免费接口单次安全上限（{max_days} 天），极易触发限流。"
            f"建议：① 改用 period='daily' 日线（或用 align_series 重采样为周线/月线）；"
            f"② 收窄时间窗至 {max_days} 天以内分段查询；③ 多年分钟历史请从 Wind/终端导出补数"
        )


def _finalize_schema(
    df: pd.DataFrame,
    schema: DatasetSchema,
    start_date: str | None,
    end_date: str | None,
) -> pd.DataFrame:
    missing = [c for c in schema.required_columns if c not in df.columns]
    if missing:
        raise SchemaDriftError(
            f"数据集 {schema.name} 映射失败，缺少必选核心列 {missing}（实际列: {list(df.columns)}）"
        )
    out = df.copy()
    if schema.is_intraday:
        out[schema.time_col] = pd.to_datetime(out[schema.time_col]).dt.strftime("%Y-%m-%d %H:%M:%S")
        out = filter_by_datetime(out, start_date, end_date, dt_col=schema.time_col)
    else:
        out = filter_by_date(out, start_date, end_date, date_col=schema.time_col)

    for col in ("open", "high", "low", "close", "volume", "hold", "settle"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")

    if schema.drop_na_cols:
        out = out.dropna(subset=list(schema.drop_na_cols))

    req = list(schema.required_columns)
    extras = [c for c in out.columns if c not in req]
    out = out[req + extras].sort_values(schema.time_col).reset_index(drop=True)
    return out


def map_direct(
    df: pd.DataFrame,
    schema_name: str,
    *,
    rename: dict[str, str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """直接映射：口径与单位已一致，仅做列名归一、日期过滤与列序对齐。"""
    if df is None or df.empty:
        return pd.DataFrame()
    schema = CANONICAL_SCHEMAS[schema_name]
    out = df.rename(columns=rename) if rename else df.copy()
    return _finalize_schema(out, schema, start_date, end_date)


def map_transform(
    df: pd.DataFrame,
    schema_name: str,
    *,
    rename: dict[str, str] | None = None,
    transforms: list[Callable[[pd.DataFrame], pd.DataFrame]] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """转换映射：先重命名并执行单位换算/复权推导等确定性转换，再对齐到内部口径大表。"""
    if df is None or df.empty:
        return pd.DataFrame()
    schema = CANONICAL_SCHEMAS[schema_name]
    out = df.rename(columns=rename) if rename else df.copy()
    for fn in transforms or ():
        out = fn(out)
    return _finalize_schema(out, schema, start_date, end_date)


def scale_volume_lots_to_shares(df: pd.DataFrame) -> pd.DataFrame:
    """转换函数：将成交量从'手'换算为'股'（×100）。"""
    out = df.copy()
    if "volume" in out.columns:
        out["volume"] = pd.to_numeric(out["volume"], errors="coerce") * 100
    return out


def ensure_volume_column(df: pd.DataFrame) -> pd.DataFrame:
    """转换函数：部分指数/官网源无成交量列时补 0 以满足核心列契约。"""
    out = df.copy()
    if "volume" not in out.columns:
        out["volume"] = 0.0
    return out


def adjust_ohlc_by_adj_close(df: pd.DataFrame) -> pd.DataFrame:
    """转换函数：利用 Yahoo 的 adj close / close 比例将 OHLC 等比换算为近似前复权价。"""
    out = df.copy()
    adj_col = next((c for c in ("adj close", "adj_close") if c in out.columns), None)
    if adj_col is None or "close" not in out.columns:
        return out
    close = pd.to_numeric(out["close"], errors="coerce")
    adj = pd.to_numeric(out[adj_col], errors="coerce")
    factor = (adj / close).where(close.notna() & (close != 0), 1.0)
    for col in ("open", "high", "low", "close"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce") * factor
    return out


def to_yahoo_symbol(code: str, market: str) -> str:
    """标准代码 → Yahoo Finance ticker。"""
    s = str(code).strip()
    if market == "a":
        m = re.fullmatch(r"(sh|sz|bj)?(\d{6})", s, flags=re.IGNORECASE)
        if not m:
            return s
        prefix, digits = (m.group(1) or "").lower(), m.group(2)
        if prefix == "sh" or (not prefix and digits.startswith(("6", "5", "9"))):
            return f"{digits}.SS"
        if prefix == "sz" or (not prefix and digits.startswith(("0", "1", "2", "3"))):
            return f"{digits}.SZ"
        return f"{digits}.BJ"
    if market == "hk":
        digits = re.sub(r"\.hk$", "", s, flags=re.IGNORECASE).lstrip("0") or "0"
        return f"{digits.zfill(4)}.HK"
    if market == "us":
        return s.upper()
    if market == "index":
        m = re.fullmatch(r"(sh|sz)?(\d{6})", s, flags=re.IGNORECASE)
        if not m:
            return s
        prefix, digits = (m.group(1) or "").lower(), m.group(2)
        if digits == "000001":
            return "000001.SS"
        if prefix == "sz" or digits.startswith("399"):
            return f"{digits}.SZ"
        return f"{digits}.SS"
    return s


def to_stooq_symbol(code: str, market: str) -> str:
    """标准代码 → Stooq ticker。"""
    s = str(code).strip()
    if market in ("a", "etf"):
        digits = re.sub(r"^(sh|sz|bj)", "", s, flags=re.IGNORECASE)
        digits = re.sub(r"\.(sh|sz|bj)$", "", digits, flags=re.IGNORECASE)
        return f"{digits}.cn"
    if market == "hk":
        digits = re.sub(r"\.hk$", "", s, flags=re.IGNORECASE).lstrip("0") or "0"
        return f"{digits}.hk"
    if market == "us":
        return f"{s.lower()}.us"
    if market == "index":
        digits = re.sub(r"^(sh|sz)", "", s, flags=re.IGNORECASE)
        if digits == "000001":
            return "^shc"
        return f"{digits}.cn"
    if market == "fx":
        return re.sub(r"=x$", "", s, flags=re.IGNORECASE).lower()
    return s.lower()


def to_baostock_symbol(code: str) -> str:
    """标准 A 股/指数代码 → Baostock ``sh.600519`` / ``sz.000001``。"""
    s = str(code).strip().lower()
    m = re.fullmatch(r"(sh|sz)(\d{6})", s)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    if re.fullmatch(r"\d{6}", s):
        prefix = "sh" if s.startswith(("6", "5", "9", "000")) else "sz"
        return f"{prefix}.{s}"
    return s
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_schema.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/schema.py tests/test_schema.py
git commit -m "feat(schema): add canonical dataset schemas, mappers and preflight minute guard"
```

---

### Task 4: Create `providers/router.py` — Vendor Circuit Breaker, Error Classifier & Session Region Hint

**Files:**
- Create: `src/local_datasource/providers/router.py`
- Create: `tests/test_router.py`

- [ ] **Step 1: Write failing tests in `tests/test_router.py`**

Create `tests/test_router.py`:

```python
import pandas as pd
import pytest

from local_datasource.config import RoutingConfig
from local_datasource.providers.common import CoverageError
from local_datasource.providers.router import (
    EmptySourceError,
    SourceCandidate,
    SourceRouter,
)
from local_datasource.providers.schema import SchemaDriftError


def _ok_df() -> pd.DataFrame:
    return pd.DataFrame({"date": ["2026-01-02"], "close": [10.0]})


def test_router_uses_primary_and_formats_source_label():
    router = SourceRouter()
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", lambda: _ok_df()),
            SourceCandidate("yahoo", "overseas", lambda: _ok_df()),
        ],
    )
    assert res.source == "sina"
    assert res.fallback_from is None
    assert res.format_label() == "sina"


def test_router_failover_and_vendor_cooldown_shared_across_datasets():
    now = [1000.0]
    router = SourceRouter(clock=lambda: now[0])
    calls = {"sina": 0, "eastmoney": 0}

    def fail_sina():
        calls["sina"] += 1
        raise ConnectionError("429 Too Many Requests")

    def ok_em():
        calls["eastmoney"] += 1
        return _ok_df()

    res1 = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", fail_sina),
            SourceCandidate("eastmoney", "cn", ok_em),
        ],
    )
    assert res1.source == "eastmoney"
    assert res1.format_label() == "eastmoney (fallback)"
    assert calls == {"sina": 1, "eastmoney": 1}

    # Different dataset should skip cooled-down sina immediately
    res2 = router.fetch(
        "etf_daily",
        [
            SourceCandidate("sina", "cn", fail_sina),
            SourceCandidate("eastmoney", "cn", ok_em),
        ],
    )
    assert res2.source == "eastmoney"
    assert calls["sina"] == 1
    assert calls["eastmoney"] == 2

    # After 181s cooldown expires, sina is retried
    now[0] += 181.0
    res3 = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", lambda: _ok_df()),
            SourceCandidate("eastmoney", "cn", ok_em),
        ],
    )
    assert res3.source == "sina"


def test_router_exponential_backoff_and_half_open_probe():
    now = [1000.0]
    router = SourceRouter(
        routing_config=RoutingConfig(cooldown_steps=[10, 30, 90]),
        clock=lambda: now[0],
    )
    # Fail sina -> 10s cooldown; fail yahoo -> 10s cooldown
    with pytest.raises(ValueError, match="均失败"):
        router.fetch(
            "stock_daily",
            [
                SourceCandidate("sina", "cn", lambda: (_ for _ in ()).throw(TimeoutError("timeout"))),
                SourceCandidate("yahoo", "overseas", lambda: (_ for _ in ()).throw(TimeoutError("timeout"))),
            ],
        )
    # Advance 5s: both still in cooldown, but half-open probes earliest-expiring source (sina)
    now[0] += 5.0
    probed = []
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", lambda: (probed.append("sina"), _ok_df())[1]),
            SourceCandidate("yahoo", "overseas", lambda: (probed.append("yahoo"), _ok_df())[1]),
        ],
    )
    assert probed == ["sina"]
    assert res.source == "sina"


def test_router_empty_data_switches_without_cooling_vendor():
    router = SourceRouter()
    calls = {"sina": 0}

    def empty_sina():
        calls["sina"] += 1
        raise EmptySourceError("no rows")

    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", empty_sina),
            SourceCandidate("eastmoney", "cn", lambda: _ok_df()),
        ],
    )
    assert res.source == "eastmoney"
    assert not router.is_in_cooldown("sina")


def test_router_business_and_coverage_errors_propagate_immediately():
    router = SourceRouter()
    called_backup = []
    with pytest.raises(CoverageError):
        router.fetch(
            "stock_min",
            [
                SourceCandidate("sina", "cn", lambda: (_ for _ in ()).throw(CoverageError("too early"))),
                SourceCandidate("eastmoney", "cn", lambda: (called_backup.append(1), _ok_df())[1]),
            ],
        )
    assert called_backup == []


def test_router_schema_drift_triggers_cooldown_and_failover():
    router = SourceRouter()
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", lambda: (_ for _ in ()).throw(SchemaDriftError("missing close"))),
            SourceCandidate("eastmoney", "cn", lambda: _ok_df()),
        ],
    )
    assert res.source == "eastmoney"
    assert router.is_in_cooldown("sina")


def test_router_session_region_hint_prioritizes_overseas_after_multi_cn_hard_failures():
    router = SourceRouter()
    # Two CN vendors fail with hard network errors, yahoo succeeds -> session hint shifts to overseas
    res1 = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", lambda: (_ for _ in ()).throw(ConnectionError("blocked"))),
            SourceCandidate("eastmoney", "cn", lambda: (_ for _ in ()).throw(ConnectionError("blocked"))),
            SourceCandidate("yahoo", "overseas", lambda: _ok_df()),
        ],
    )
    assert res1.source == "yahoo"

    # On next call with fresh untested CN vendor (tencent) + yahoo, overseas is tried first
    order = []
    res2 = router.fetch(
        "index_daily",
        [
            SourceCandidate("tencent", "cn", lambda: (order.append("tencent"), _ok_df())[1]),
            SourceCandidate("yahoo", "overseas", lambda: (order.append("yahoo"), _ok_df())[1]),
        ],
    )
    assert order == ["yahoo"]
    assert res2.source == "yahoo"


def test_router_respects_disabled_sources():
    router = SourceRouter(routing_config=RoutingConfig(disabled_sources=["sina"]))
    res = router.fetch(
        "stock_daily",
        [
            SourceCandidate("sina", "cn", lambda: _ok_df()),
            SourceCandidate("eastmoney", "cn", lambda: _ok_df()),
        ],
    )
    assert res.source == "eastmoney"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_router.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'local_datasource.providers.router'`

- [ ] **Step 3: Implement `src/local_datasource/providers/router.py`**

Create `src/local_datasource/providers/router.py`:

```python
"""多源优先级路由引擎：厂商级熔断冷却、三类错误分类与会话内区域优先级微调。"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from typing import Callable, Literal, Sequence

import pandas as pd
import requests

from local_datasource.config import RoutingConfig, load_config
from local_datasource.providers.common import CoverageError
from local_datasource.providers.schema import SchemaDriftError

Region = Literal["cn", "overseas"]


class EmptySourceError(ValueError):
    """上游正常响应但针对当前标的返回空数据（切源，但不冷却厂商）。"""


class BusinessInputError(ValueError):
    """业务参数/护栏错误（直接向调用方报错，不切源、不冷却）。"""


@dataclass(frozen=True)
class SourceCandidate:
    vendor: str
    region: Region
    fetcher: Callable[[], pd.DataFrame]
    note: str | None = None


@dataclass
class VendorHealth:
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    last_error: str = ""


@dataclass(frozen=True)
class FetchResult:
    df: pd.DataFrame
    source: str
    fallback_from: str | None = None
    note: str | None = None

    def format_label(self) -> str:
        tags: list[str] = []
        if self.fallback_from:
            tags.append("fallback")
        if self.note:
            tags.append(self.note)
        if tags:
            return f"{self.source} ({', '.join(tags)})"
        return self.source


def classify_error(exc: Exception) -> Literal["business", "empty", "hard"]:
    """三类错误分类：business（不切不冷）/ empty（切源不冷）/ hard（切源并冷却）。"""
    if isinstance(exc, (CoverageError, BusinessInputError)):
        return "business"
    if isinstance(exc, EmptySourceError):
        return "empty"
    if isinstance(
        exc,
        (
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
    if any(k in msg for k in ("429", "403", "502", "503", "504", "timeout", "timed out", "不可达", "rate limit", "too many", "connection", "proxy", "ssl")):
        return "hard"
    if any(k in msg for k in ("no data", "返回空", "无数据", "empty")):
        return "empty"
    return "hard"


class SourceRouter:
    """进程内多源路由器（支持厂商级共享熔断、指数退避、全灭探测与轻量区域微调）。"""

    def __init__(
        self,
        routing_config: RoutingConfig | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._config = routing_config
        self._clock = clock or time.monotonic
        self._health: dict[str, VendorHealth] = {}
        self._preferred_region: Region | None = None

    def _get_config(self) -> RoutingConfig:
        if self._config is not None:
            return self._config
        return load_config().routing

    def reset(self) -> None:
        self._health.clear()
        self._preferred_region = None

    def is_in_cooldown(self, vendor: str) -> bool:
        h = self._health.get(vendor)
        return h is not None and h.cooldown_until > self._clock()

    def _record_hard_failure(self, vendor: str, err: str, steps: list[int]) -> None:
        h = self._health.setdefault(vendor, VendorHealth())
        h.consecutive_failures += 1
        idx = min(h.consecutive_failures - 1, max(len(steps) - 1, 0))
        cooldown = steps[idx] if steps else 180
        h.cooldown_until = self._clock() + cooldown
        h.last_error = err

    def _record_success(self, vendor: str) -> None:
        h = self._health.setdefault(vendor, VendorHealth())
        h.consecutive_failures = 0
        h.cooldown_until = 0.0
        h.last_error = ""

    def _order_candidates(
        self,
        candidates: Sequence[SourceCandidate],
        disabled: set[str],
    ) -> tuple[list[SourceCandidate], bool]:
        active = [c for c in candidates if c.vendor not in disabled]
        if not active:
            return [], False

        if self._preferred_region is not None:
            preferred = [c for c in active if c.region == self._preferred_region]
            others = [c for c in active if c.region != self._preferred_region]
            ordered = preferred + others
        else:
            ordered = list(active)

        healthy = [c for c in ordered if not self.is_in_cooldown(c.vendor)]
        if healthy:
            return healthy, False

        # 全灭自愈（Half-Open）：挑选剩余冷却时间最短的 1 个源探测
        earliest = min(
            ordered,
            key=lambda c: self._health.get(c.vendor, VendorHealth()).cooldown_until,
        )
        return [earliest], True

    def _run_with_timeout(self, fn: Callable[[], pd.DataFrame], timeout: float) -> pd.DataFrame:
        if timeout <= 0:
            return fn()
        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(fn)
            return fut.result(timeout=timeout)

    def fetch(
        self,
        dataset: str,
        candidates: Sequence[SourceCandidate],
        *,
        use_timeout: bool = False,
    ) -> FetchResult:
        cfg = self._get_config()
        disabled = set(cfg.disabled_sources)
        ordered, is_half_open = self._order_candidates(candidates, disabled)
        if not ordered:
            raise ValueError(f"{dataset} 无可用数据源（可能已全部在 routing.disabled_sources 中禁用）")

        primary_vendor = candidates[0].vendor
        failures: list[str] = []
        hard_failed_regions: dict[Region, int] = {"cn": 0, "overseas": 0}
        last_exc: Exception | None = None

        for cand in ordered:
            try:
                df = (
                    self._run_with_timeout(cand.fetcher, cfg.timeout_seconds)
                    if use_timeout
                    else cand.fetcher()
                )
                if df is None or df.empty:
                    raise EmptySourceError(f"{cand.vendor} 返回空数据")
                self._record_success(cand.vendor)
                # 仅当另一区域有 >=2 个厂商连片硬故障且当前区域成功时，微调会话区域偏好
                other_region: Region = "overseas" if cand.region == "cn" else "cn"
                if hard_failed_regions[other_region] >= 2:
                    self._preferred_region = cand.region
                elif is_half_open and self._preferred_region is not None and cand.region != self._preferred_region:
                    self._preferred_region = cand.region

                fallback_from = primary_vendor if cand.vendor != primary_vendor else None
                return FetchResult(
                    df=df,
                    source=cand.vendor,
                    fallback_from=fallback_from,
                    note=cand.note,
                )
            except Exception as exc:  # noqa: BLE001
                kind = classify_error(exc)
                if kind == "business":
                    raise
                if kind == "hard":
                    self._record_hard_failure(cand.vendor, f"{type(exc).__name__}: {exc}", cfg.cooldown_steps)
                    hard_failed_regions[cand.region] += 1
                failures.append(f"{cand.vendor}({type(exc).__name__}: {exc})")
                last_exc = exc

        raise ValueError(
            f"{dataset} 所有候选数据源均失败（依次尝试: {'; '.join(failures)}），该源在当前网络不可达或无数据。请检查网络/代理或代码后重试"
        ) from last_exc


_DEFAULT_ROUTER = SourceRouter()


def get_router() -> SourceRouter:
    """获取进程内全局共享的 SourceRouter 单例。"""
    return _DEFAULT_ROUTER
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_router.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/router.py tests/test_router.py
git commit -m "feat(router): add vendor-level circuit breaker, error classifier and session region hint"
```

---

### Task 5: Create `providers/sources.py` — Tencent HTTP, Sohu HTTP, Stooq CSV & Lazy Baostock

**Files:**
- Create: `src/local_datasource/providers/sources.py`
- Modify: `pyproject.toml:6-15`
- Create: `tests/test_sources.py`

- [ ] **Step 1: Write failing tests in `tests/test_sources.py`**

Create `tests/test_sources.py`:

```python
from unittest.mock import MagicMock, patch

import pandas as pd

from local_datasource.providers.sources import (
    fetch_sohu_http_daily,
    fetch_stooq_daily,
    fetch_tencent_http_daily,
    fetch_tencent_http_min,
)


def test_fetch_tencent_http_daily_parses_json():
    payload = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-01-02", "1500.0", "1520.0", "1530.0", "1490.0", "12000"],
                ]
            }
        },
    }
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    with patch("local_datasource.providers.sources.requests.get", return_value=resp):
        df = fetch_tencent_http_daily("sh600519", "2026-01-01", "2026-01-10", adjust="qfq")
    assert list(df.columns) == ["date", "open", "close", "high", "low", "volume"]
    assert df["close"].iloc[0] == "1520.0"


def test_fetch_tencent_http_min_parses_json():
    payload = {
        "code": 0,
        "data": {
            "sh600519": {
                "m5": [
                    ["202601020935", "1500.0", "1505.0", "1510.0", "1498.0", "500"],
                ]
            }
        },
    }
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    with patch("local_datasource.providers.sources.requests.get", return_value=resp):
        df = fetch_tencent_http_min("sh600519", freq="5")
    assert list(df.columns) == ["datetime", "open", "close", "high", "low", "volume"]
    assert df["datetime"].iloc[0] == "2026-01-02 09:35:00"


def test_fetch_sohu_http_daily_parses_json():
    payload = [
        {
            "status": 0,
            "hq": [
                ["2026-01-02", "1500.0", "1520.0", "20.0", "1.3%", "1490.0", "1530.0", "12000", "180000", "0.1%"]
            ],
        }
    ]
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    with patch("local_datasource.providers.sources.requests.get", return_value=resp):
        df = fetch_sohu_http_daily("cn_600519", "2026-01-01", "2026-01-10")
    assert list(df.columns) == ["date", "open", "close", "low", "high", "volume"]
    assert df["date"].iloc[0] == "2026-01-02"


def test_fetch_stooq_daily_parses_csv():
    csv_text = "Date,Open,High,Low,Close,Volume\n2026-01-02,100,105,99,104,50000\n"
    resp = MagicMock()
    resp.text = csv_text
    resp.raise_for_status.return_value = None
    with patch("local_datasource.providers.sources.requests.get", return_value=resp):
        df = fetch_stooq_daily("aapl.us", "2026-01-01", "2026-01-10")
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume"]
    assert df["close"].iloc[0] == 104
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_sources.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'local_datasource.providers.sources'`

- [ ] **Step 3: Implement `src/local_datasource/providers/sources.py` and add `baostock` to `pyproject.toml`**

Create `src/local_datasource/providers/sources.py`:

```python
"""独立免 Key 上游直连与轻量兜底库适配器。

- 腾讯公共 HTTP K 线（ifzq.gtimg.cn）：支持 A 股/港股/美股/ETF/指数日线及分钟线
- 搜狐股票公共 HTTP 日线（q.stock.sohu.com）：支持 A 股/指数日线
- Stooq 公共 CSV 日线（stooq.com）：免 Key 境外独立源，支持美/港/A 股/ETF/指数/外汇
- Baostock（证券宝）：懒加载兜底，支持 A 股日线与 5/15/30/60 分钟线
"""
from __future__ import annotations

import io
from datetime import datetime

import pandas as pd
import requests

_HEADERS = {"User-Agent": "Mozilla/5.0"}
_DEFAULT_TIMEOUT = 15


def fetch_tencent_http_daily(
    tx_symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
    limit: int = 800,
) -> pd.DataFrame:
    """腾讯公共 HTTP 日线（fqkline/get）。volume 原始单位通常为手，由上层 schema 换算。"""
    adj = adjust if adjust in ("qfq", "hfq") else ""
    s = start_date or ""
    e = end_date or ""
    param = f"{tx_symbol},day,{s},{e},{limit},{adj}"
    r = requests.get(
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
        params={"param": param},
        headers=_HEADERS,
        timeout=_DEFAULT_TIMEOUT,
    )
    r.raise_for_status()
    payload = r.json()
    node = (payload.get("data") or {}).get(tx_symbol) or {}
    rows = node.get(f"{adj}day") or node.get("day") or []
    if not rows:
        return pd.DataFrame()
    trimmed = [row[:6] for row in rows if len(row) >= 6]
    return pd.DataFrame(trimmed, columns=["date", "open", "close", "high", "low", "volume"])


def fetch_tencent_http_min(tx_symbol: str, freq: str = "5", limit: int = 640) -> pd.DataFrame:
    """腾讯公共 HTTP 分钟线（mkline）。支持 1/5/15/30/60 分钟。"""
    period_key = f"m{freq}"
    r = requests.get(
        "https://ifzq.gtimg.cn/appstock/app/kline/mkline",
        params={"param": f"{tx_symbol},{period_key},,{limit}"},
        headers=_HEADERS,
        timeout=_DEFAULT_TIMEOUT,
    )
    r.raise_for_status()
    payload = r.json()
    node = (payload.get("data") or {}).get(tx_symbol) or {}
    rows = node.get(period_key) or []
    if not rows:
        return pd.DataFrame()
    records = []
    for row in rows:
        if len(row) < 6:
            continue
        ts = str(row[0])
        if len(ts) == 12 and ts.isdigit():
            ts = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]} {ts[8:10]}:{ts[10:12]}:00"
        records.append([ts, row[1], row[2], row[3], row[4], row[5]])
    return pd.DataFrame(records, columns=["datetime", "open", "close", "high", "low", "volume"])


def fetch_sohu_http_daily(
    sohu_code: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """搜狐证券公共 HTTP 日线（hisHq）。sohu_code 如 cn_600519 或 zs_000300。"""
    s = (start_date or "1990-01-01").replace("-", "")
    e = (end_date or datetime.now().strftime("%Y-%m-%d")).replace("-", "")
    r = requests.get(
        "https://q.stock.sohu.com/hisHq",
        params={"code": sohu_code, "start": s, "end": e},
        headers=_HEADERS,
        timeout=_DEFAULT_TIMEOUT,
    )
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, list) or not data or data[0].get("status") != 0:
        return pd.DataFrame()
    hq = data[0].get("hq") or []
    if not hq:
        return pd.DataFrame()
    # [date, open, close, chg, chg_pct, low, high, volume, amount, turnover]
    records = [[row[0], row[1], row[2], row[5], row[6], row[7]] for row in hq if len(row) >= 8]
    return pd.DataFrame(records, columns=["date", "open", "close", "low", "high", "volume"])


def fetch_stooq_daily(
    stooq_symbol: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """Stooq 公共免 Key CSV 日线（海外独立源）。"""
    params: dict[str, str] = {"s": stooq_symbol, "i": "d"}
    if start_date:
        params["d1"] = start_date.replace("-", "")
    if end_date:
        params["d2"] = end_date.replace("-", "")
    r = requests.get(
        "https://stooq.com/q/d/l/",
        params=params,
        headers=_HEADERS,
        timeout=_DEFAULT_TIMEOUT,
    )
    r.raise_for_status()
    text = r.text.strip()
    if not text or "No data" in text or "Exceeded" in text:
        if "Exceeded" in text:
            raise ConnectionError("Stooq 429 rate limit exceeded")
        return pd.DataFrame()
    df = pd.read_csv(io.StringIO(text))
    df.columns = [str(c).strip().lower() for c in df.columns]
    return df


def fetch_baostock_daily(
    bs_code: str,
    start_date: str | None = None,
    end_date: str | None = None,
    adjust: str = "qfq",
) -> pd.DataFrame:
    """Baostock 懒加载日线兜底（免费免注册）。adjust: qfq->2, hfq->1, none->3。"""
    import baostock as bs

    adj_map = {"hfq": "1", "qfq": "2", "none": "3", "": "3"}
    adj_flag = adj_map.get(adjust, "2")
    lg = bs.login()
    if lg.error_code != "0":
        raise ConnectionError(f"baostock login failed: {lg.error_msg}")
    try:
        rs = bs.query_history_k_data_plus(
            bs_code,
            "date,open,high,low,close,volume,amount",
            start_date=start_date or "1990-01-01",
            end_date=end_date or datetime.now().strftime("%Y-%m-%d"),
            frequency="d",
            adjustflag=adj_flag,
        )
        if rs.error_code != "0":
            raise ConnectionError(f"baostock query failed: {rs.error_msg}")
        rows = []
        while rs.next():
            rows.append(rs.get_row_data())
        return pd.DataFrame(rows, columns=rs.fields) if rows else pd.DataFrame()
    finally:
        bs.logout()


def fetch_baostock_min(
    bs_code: str,
    freq: str,
    start_date: str,
    end_date: str,
    adjust: str = "none",
) -> pd.DataFrame:
    """Baostock 懒加载分钟线兜底（支持 5/15/30/60 分钟）。"""
    if freq not in ("5", "15", "30", "60"):
        return pd.DataFrame()
    import baostock as bs

    adj_map = {"hfq": "1", "qfq": "2", "none": "3", "": "3"}
    adj_flag = adj_map.get(adjust, "3")
    lg = bs.login()
    if lg.error_code != "0":
        raise ConnectionError(f"baostock login failed: {lg.error_msg}")
    try:
        rs = bs.query_history_k_data_plus(
            bs_code,
            "time,open,high,low,close,volume,amount",
            start_date=start_date,
            end_date=end_date,
            frequency=freq,
            adjustflag=adj_flag,
        )
        if rs.error_code != "0":
            raise ConnectionError(f"baostock min query failed: {rs.error_msg}")
        rows = []
        while rs.next():
            row = rs.get_row_data()
            # time 格式 YYYYMMDDHHMMSSmmm → YYYY-MM-DD HH:MM:SS
            t = str(row[0])
            if len(t) >= 14:
                row[0] = f"{t[:4]}-{t[4:6]}-{t[6:8]} {t[8:10]}:{t[10:12]}:{t[12:14]}"
            rows.append(row)
        if not rows:
            return pd.DataFrame()
        cols = ["datetime" if f == "time" else f for f in rs.fields]
        return pd.DataFrame(rows, columns=cols)
    finally:
        bs.logout()
```

Add `"baostock>=0.8.9"` to `dependencies` in `pyproject.toml`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_sources.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/sources.py tests/test_sources.py pyproject.toml
git commit -m "feat(sources): add Tencent HTTP, Sohu HTTP, Stooq CSV and lazy Baostock adapters"
```

---

### Task 6: Wire `providers/stock.py` — Multi-Source Routing & Pre-Flight Guard

**Files:**
- Modify: `src/local_datasource/providers/stock.py`
- Modify: `tests/test_stock.py`

- [ ] **Step 1: Write failing tests in `tests/test_stock.py`**

Append offline failover and pre-flight guard tests to `tests/test_stock.py`:

```python
from unittest.mock import patch
import pandas as pd
import pytest
from local_datasource.providers.router import get_router
from local_datasource.providers.stock import query_stock


def test_query_stock_a_daily_falls_back_to_eastmoney_when_sina_fails(tmp_path):
    get_router().reset()
    em_df = pd.DataFrame({
        "日期": ["2026-01-02"],
        "开盘": [1500.0],
        "收盘": [1520.0],
        "最高": [1530.0],
        "最低": [1490.0],
        "成交量": [100],
        "成交额": [15200000.0],
    })
    out = str(tmp_path / "a.csv")
    with (
        patch("local_datasource.providers.stock.ak.stock_zh_a_hist_sina", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.stock.ak.stock_zh_a_hist_em", return_value=em_df),
    ):
        _, summary = query_stock("600519", "a", "2026-01-01", "2026-01-10", out)
    assert "Source: eastmoney (fallback)" in summary
    saved = pd.read_csv(out)
    assert saved["volume"].iloc[0] == 10000  # 100 手 -> 10000 股


def test_query_stock_a_min_blocked_by_preflight_guard_before_network(tmp_path):
    get_router().reset()
    out = str(tmp_path / "min.csv")
    with patch("local_datasource.providers.common.ak.stock_zh_a_hist_min_sina") as mock_sina:
        with pytest.raises(ValueError, match="高频前置护栏"):
            query_stock("600519", "a", "2025-01-01", "2026-01-01", out, period="min", freq="1")
        mock_sina.assert_not_called()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_stock.py -v`
Expected: FAIL on new failover & pre-flight guard assertions

- [ ] **Step 3: Refactor `src/local_datasource/providers/stock.py` to use `SourceRouter` + `schema.py`**

Implement candidate builders in `src/local_datasource/providers/stock.py`:
- **A 股日线（7 源）**：
  1. `sina`: `ak.stock_zh_a_hist_sina` → `map_direct(..., "stock_daily")`
  2. `eastmoney`: `ak.stock_zh_a_hist_em` → `map_transform(..., "stock_daily", rename=_EM_CN_MAP, transforms=[scale_volume_lots_to_shares])`
  3. `tencent`: `ak.stock_zh_a_hist_tx` (with `fetch_tencent_http_daily` fallback) → `map_transform(..., "stock_daily", transforms=[scale_volume_lots_to_shares])`
  4. `sohu`: `fetch_sohu_http_daily(f"cn_{digits}", ...)` → `map_transform(..., "stock_daily", transforms=[scale_volume_lots_to_shares])` (note: `"unadjusted"` if `adjust != "none"`)
  5. `yahoo`: `fetch_yahoo_daily(to_yahoo_symbol(symbol, "a"), ..., ["date","open","high","low","close","adj close","volume"])` → `map_transform` with `adjust_ohlc_by_adj_close` if `adjust == "qfq"` (note: `"adj≈qfq"` or `"unadjusted"`)
  6. `stooq`: `fetch_stooq_daily(to_stooq_symbol(symbol, "a"), ...)` → `map_direct(..., "stock_daily")` (note: `"unadjusted"` if `adjust == "hfq"`)
  7. `baostock`: `fetch_baostock_daily(to_baostock_symbol(symbol), ...)` → `map_direct(..., "stock_daily")`
- **A 股分钟线（4 源）**：先调 `guard_preflight_minute_span(freq, start_date, end_date)`，再路由 `sina` → `eastmoney` (`stock_zh_a_hist_min_em` + `scale_volume_lots_to_shares`) → `tencent` (`fetch_tencent_http_min` + `scale_volume_lots_to_shares`) → `baostock` (`fetch_baostock_min`).
- **港股日线（5 源）**：`sina` → `eastmoney` (`stock_hk_hist_em`) → `tencent` (`fetch_tencent_http_daily(f"hk{symbol}", ...)`) → `yahoo` (`to_yahoo_symbol`) → `stooq` (`to_stooq_symbol`).
- **美股日线（5 源）**：`sina` → `eastmoney` (`stock_us_hist_em`) → `tencent` (`fetch_tencent_http_daily(f"us{symbol}", ...)`) → `yahoo` → `stooq`.
- **`resolve_stock_code`（2 源）**：通过 `get_router().fetch("resolve_stock_code", [sina_suggest, eastmoney_spot])` 共享熔断状态；若两源均返回空结果（如城投非上市发行人），保持返回空 CSV 不报错的既有契约。
- 输出调用 `format_csv_output(res.df, file_path, source_label=res.format_label())`。

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_stock.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/stock.py tests/test_stock.py
git commit -m "feat(stock): wire multi-source failover, canonical schema and preflight guard"
```

---

### Task 7: Wire `providers/yahoo.py` — Multi-Source Daily Routing & Pre-Flight Guard

**Files:**
- Modify: `src/local_datasource/providers/yahoo.py`
- Modify: `tests/test_yahoo.py`

- [ ] **Step 1: Write failing tests in `tests/test_yahoo.py`**

Append to `tests/test_yahoo.py`:

```python
from unittest.mock import patch
import pandas as pd
import pytest
from local_datasource.providers.router import get_router
from local_datasource.providers.yahoo import query_yfinance


def test_query_yfinance_daily_auto_falls_back_from_sina_to_yahoo(tmp_path):
    get_router().reset()
    yf_df = pd.DataFrame({
        "date": ["2026-01-02"],
        "open": [200.0],
        "high": [205.0],
        "low": [199.0],
        "close": [204.0],
        "volume": [1000000],
    })
    out = str(tmp_path / "aapl.csv")
    with (
        patch("local_datasource.providers.yahoo._query_akshare", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.yahoo._query_eastmoney_us", side_effect=ConnectionError("blocked")),
        patch("local_datasource.providers.yahoo._query_tencent_us", side_effect=ConnectionError("blocked")),
        patch("local_datasource.providers.yahoo._query_yfinance", return_value=yf_df),
    ):
        _, summary = query_yfinance("AAPL", start_date="2026-01-01", end_date="2026-01-10", file_path=out)
    assert "Source: yahoo (fallback)" in summary


def test_query_yfinance_use_yfinance_true_falls_back_to_stooq_on_rate_limit(tmp_path):
    get_router().reset()
    stooq_df = pd.DataFrame({
        "date": ["2026-01-02"],
        "open": [200.0],
        "high": [205.0],
        "low": [199.0],
        "close": [204.0],
        "volume": [1000000],
    })
    out = str(tmp_path / "aapl_stooq.csv")
    with (
        patch("local_datasource.providers.yahoo._query_yfinance", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.yahoo.fetch_stooq_daily", return_value=stooq_df),
    ):
        _, summary = query_yfinance("AAPL", start_date="2026-01-01", end_date="2026-01-10", file_path=out, use_yfinance=True)
    assert "Source: stooq (fallback)" in summary
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_yahoo.py -v`
Expected: FAIL

- [ ] **Step 3: Update `src/local_datasource/providers/yahoo.py`**

- When `interval != "1d"` and `start_date`/`end_date` are provided: run `guard_preflight_minute_span(interval, start_date, end_date)` in addition to existing `CoverageError` window checks.
- When `interval == "1d"` and `not prepost`:
  - For regular US stocks/ETFs:
    - Default (`use_yfinance=False`): `sina` → `eastmoney` (`_query_eastmoney_us`) → `tencent` (`_query_tencent_us`) → `yahoo` (`_query_yfinance`) → `stooq` (`fetch_stooq_daily`).
    - When `use_yfinance=True`: promote `yahoo` → `stooq` → `sina` → `eastmoney` → `tencent`.
  - For foreign symbols (`^...`, `...=F`, `...=X`): `yahoo` → `stooq` (via `to_stooq_symbol`).
- Pass `source_label=res.format_label()` to `format_csv_output`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_yahoo.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/yahoo.py tests/test_yahoo.py
git commit -m "feat(yahoo): wire multi-source routing for US/global daily and preflight guard"
```

---

### Task 8: Wire `providers/etf.py` and `providers/index.py`

**Files:**
- Modify: `src/local_datasource/providers/etf.py`
- Modify: `src/local_datasource/providers/index.py`
- Modify: `tests/test_etf.py`, `tests/test_index.py`

- [ ] **Step 1: Write failing tests in `tests/test_etf.py` and `tests/test_index.py`**

Append to `tests/test_etf.py`:

```python
from unittest.mock import patch
import pandas as pd
import pytest
from local_datasource.providers.etf import query_etf
from local_datasource.providers.router import get_router


def test_query_etf_daily_falls_back_to_eastmoney(tmp_path):
    get_router().reset()
    em_df = pd.DataFrame({
        "日期": ["2026-01-02"],
        "开盘": [4.0],
        "收盘": [4.1],
        "最高": [4.2],
        "最低": [3.9],
        "成交量": [1000],
    })
    out = str(tmp_path / "etf.csv")
    with (
        patch("local_datasource.providers.etf.ak.fund_etf_hist_sina", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.etf.ak.fund_etf_hist_em", return_value=em_df),
    ):
        _, summary = query_etf("510300", out, start_date="2026-01-01", end_date="2026-01-10")
    assert "Source: eastmoney (fallback)" in summary
```

Append to `tests/test_index.py`:

```python
from unittest.mock import patch
import pandas as pd
from local_datasource.providers.index import query_index
from local_datasource.providers.router import get_router


def test_query_index_hs_daily_falls_back_to_tencent(tmp_path):
    get_router().reset()
    tx_df = pd.DataFrame({
        "date": ["2026-01-02"],
        "open": [3800.0],
        "close": [3850.0],
        "high": [3860.0],
        "low": [3790.0],
        "amount": [100000.0],
    })
    out = str(tmp_path / "idx.csv")
    with (
        patch("local_datasource.providers.index.ak.index_zh_daily_sina", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.index.ak.index_zh_hist_em", side_effect=ConnectionError("blocked")),
        patch("local_datasource.providers.index.ak.index_zh_daily_tx", return_value=tx_df),
    ):
        _, summary = query_index("000300", out, start_date="2026-01-01", end_date="2026-01-10")
    assert "Source: tencent (fallback)" in summary
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_etf.py tests/test_index.py -v`
Expected: FAIL

- [ ] **Step 3: Update `src/local_datasource/providers/etf.py` and `src/local_datasource/providers/index.py`**

- `etf.py`:
  - `period="daily"` (5 sources): `sina` (`fund_etf_hist_sina`) → `eastmoney` (`fund_etf_hist_em`, `scale_volume_lots_to_shares`) → `tencent` (`fetch_tencent_http_daily`, `scale_volume_lots_to_shares`) → `yahoo` (`to_yahoo_symbol(code, "a")`) → `stooq` (`to_stooq_symbol(code, "etf")`).
  - `period="min"` (3 sources): `guard_preflight_minute_span` first, then `sina` (`fetch_tencent_minute`) → `eastmoney` (`fund_etf_hist_min_em`) → `tencent` (`fetch_tencent_http_min`).
- `index.py`:
  - `series="sina"` daily (7 sources): `sina` (`index_zh_daily_sina`) → `eastmoney` (`index_zh_hist_em`) → `tencent` (`index_zh_daily_tx` + `ensure_volume_column`) → `sohu` (`fetch_sohu_http_daily(f"zs_{digits}")`) → `yahoo` (`to_yahoo_symbol(code, "index")`) → `stooq` (`to_stooq_symbol(code, "index")`) → `baostock` (`fetch_baostock_daily(to_baostock_symbol(code))`).
  - `series="sina"` min (3 sources): `guard_preflight_minute_span` first, then `sina` → `eastmoney` (`index_zh_hist_min_em`) → `tencent` (`fetch_tencent_http_min`).
  - `series="csindex"` daily (2 sources): `csindex` (`index_hist_csindex`) → `eastmoney` (`index_zh_hist_em`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_etf.py tests/test_index.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/etf.py src/local_datasource/providers/index.py tests/test_etf.py tests/test_index.py
git commit -m "feat(etf,index): wire multi-source routing and preflight minute guard"
```

---

### Task 9: Wire `providers/futures.py` and `providers/convertible_bond.py`

**Files:**
- Modify: `src/local_datasource/providers/futures.py`
- Modify: `src/local_datasource/providers/convertible_bond.py`
- Modify: `tests/test_futures.py`, `tests/test_convertible_bond.py`

- [ ] **Step 1: Write failing tests in `tests/test_futures.py` and `tests/test_convertible_bond.py`**

Append to `tests/test_futures.py`:

```python
from unittest.mock import patch
import pandas as pd
from local_datasource.providers.futures import query_futures
from local_datasource.providers.router import get_router


def test_query_futures_daily_falls_back_to_eastmoney(tmp_path):
    get_router().reset()
    em_df = pd.DataFrame({
        "时间": ["2026-01-02"],
        "开盘": [5000.0],
        "最高": [5100.0],
        "最低": [4950.0],
        "收盘": [5050.0],
        "成交量": [10000],
        "持仓量": [50000],
        "结算价": [5040.0],
    })
    out = str(tmp_path / "fut.csv")
    with (
        patch("local_datasource.providers.futures.ak.futures_zh_daily_sina", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.futures.ak.futures_hist_em", return_value=em_df),
    ):
        _, summary = query_futures("IM2612", out, start_date="2026-01-01", end_date="2026-01-10")
    assert "Source: eastmoney (fallback)" in summary
    saved = pd.read_csv(out)
    assert list(saved.columns[:8]) == ["date", "open", "high", "low", "close", "volume", "hold", "settle"]
```

Append to `tests/test_convertible_bond.py`:

```python
from unittest.mock import patch
import pandas as pd
from local_datasource.providers.convertible_bond import query_convertible_bond
from local_datasource.providers.router import get_router


def test_cb_overview_falls_back_to_ths(tmp_path):
    get_router().reset()
    ths_df = pd.DataFrame({"债券代码": ["113682"], "债券简称": ["益丰转债"], "正股简称": ["益丰药房"]})
    out = str(tmp_path / "cb.csv")
    with (
        patch("local_datasource.providers.convertible_bond.ak.bond_cb_list_em", side_effect=ConnectionError("blocked")),
        patch("local_datasource.providers.convertible_bond.ak.bond_cb_list_ths", return_value=ths_df),
    ):
        _, summary = query_convertible_bond(kind="overview", file_path=out, keyword="益丰")
    assert "Source: ths (fallback)" in summary
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_futures.py tests/test_convertible_bond.py -v`
Expected: FAIL

- [ ] **Step 3: Update `futures.py` and `convertible_bond.py`**

- `futures.py`:
  - `_query_hist_daily`: route `sina` (`futures_main_sina` / `futures_zh_daily_sina`) → `eastmoney` (`futures_hist_em`), mapped via `map_direct(..., "futures_daily")` preserving exact 8-column contract `date..settle`.
  - `_query_hist_minute`: call `guard_preflight_minute_span(freq, start_date, end_date)` before hitting Sina.
- `convertible_bond.py`:
  - `_query_overview`: route `eastmoney` (`bond_cb_list_em`) → `ths` (`bond_cb_list_ths`) via `get_router()`, preserving keyword filtering across both column conventions.
  - `_query_history`: when `period="min"`, call `guard_preflight_minute_span("5", start_date, end_date)` before hitting EastMoney.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_futures.py tests/test_convertible_bond.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/futures.py src/local_datasource/providers/convertible_bond.py tests/test_futures.py tests/test_convertible_bond.py
git commit -m "feat(futures,cb): wire multi-source fallback and preflight minute guard"
```

---

### Task 10: Wire `providers/fx.py` and `providers/global_rates.py`

**Files:**
- Modify: `src/local_datasource/providers/fx.py`
- Modify: `src/local_datasource/providers/global_rates.py`
- Modify: `tests/test_fx.py`, `tests/test_global_rates.py`

- [ ] **Step 1: Write failing tests in `tests/test_fx.py` and `tests/test_global_rates.py`**

Append to `tests/test_fx.py`:

```python
from unittest.mock import patch
import pandas as pd
from local_datasource.providers.fx import query_fx
from local_datasource.providers.router import get_router


def test_fx_usdcnh_falls_back_from_yahoo_to_stooq(tmp_path):
    get_router().reset()
    stooq_df = pd.DataFrame({"date": ["2026-01-02"], "open": [7.2], "high": [7.25], "low": [7.18], "close": [7.22]})
    out = str(tmp_path / "usdcnh.csv")
    with (
        patch("local_datasource.providers.fx._query_yahoo_close", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.fx.fetch_stooq_daily", return_value=stooq_df),
    ):
        _, summary = query_fx("usdcnh", out, start_date="2026-01-01", end_date="2026-01-10")
    assert "Source: stooq (fallback)" in summary
```

Append to `tests/test_global_rates.py`:

```python
from unittest.mock import patch
import pandas as pd
from local_datasource.providers.global_rates import query_global_rates
from local_datasource.providers.router import get_router


def test_global_rates_dxy_falls_back_to_stooq(tmp_path):
    get_router().reset()
    stooq_df = pd.DataFrame({"date": ["2026-01-02"], "open": [104.0], "high": [105.0], "low": [103.5], "close": [104.8]})
    out = str(tmp_path / "dxy.csv")
    with (
        patch("local_datasource.providers.global_rates._query_dxy_eastmoney", side_effect=ConnectionError("blocked")),
        patch("local_datasource.providers.global_rates._query_dxy_yfinance", side_effect=ConnectionError("429")),
        patch("local_datasource.providers.global_rates.fetch_stooq_daily", return_value=stooq_df),
    ):
        _, summary = query_global_rates("dxy", out, start_date="2026-01-01", end_date="2026-01-10")
    assert "Source: stooq (fallback)" in summary


def test_global_rates_vix_falls_back_to_yahoo(tmp_path):
    get_router().reset()
    yf_df = pd.DataFrame({"date": ["2026-01-02"], "open": [14.0], "high": [15.0], "low": [13.5], "close": [14.5]})
    out = str(tmp_path / "vix.csv")
    with (
        patch("local_datasource.providers.global_rates._query_vix_cboe", side_effect=ConnectionError("timeout")),
        patch("local_datasource.providers.global_rates.fetch_yahoo_daily", return_value=yf_df),
    ):
        _, summary = query_global_rates("vix", out, start_date="2026-01-01", end_date="2026-01-10")
    assert "Source: yahoo (fallback)" in summary
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_fx.py tests/test_global_rates.py -v`
Expected: FAIL

- [ ] **Step 3: Update `fx.py` and `global_rates.py`**

- `fx.py`:
  - `_query_usdcnh` & `_query_cross`: route `yahoo` (`_query_yahoo_close`) → `stooq` (`fetch_stooq_daily` + `map_direct(..., "fx_daily")`), return `(df, source_label)` to `format_csv_output`.
- `global_rates.py`:
  - `_query_dxy`: replace local `_first_available` with `get_router().fetch("dxy", [eastmoney, yahoo, stooq("dx.f")])`.
  - `_query_vix`: route `cboe` (`_query_vix_cboe`) → `yahoo` (`fetch_yahoo_daily("^VIX", ...)`) via `get_router().fetch("vix", ...)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_fx.py tests/test_global_rates.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```powershell
git add src/local_datasource/providers/fx.py src/local_datasource/providers/global_rates.py tests/test_fx.py tests/test_global_rates.py
git commit -m "feat(fx,global_rates): route fx, dxy and vix through unified SourceRouter"
```

---

### Task 11: Add Natural-Language Default Frequency Derivation Guide to `SKILL.md` & `server.py`

**Files:**
- Modify: `SKILL.md`
- Modify: `src/local_datasource/server.py`

- [ ] **Step 1: Add frequency derivation table to `SKILL.md`**

In `SKILL.md` under `## 自然语言 → 参数映射约定`, add a concise subsection `### 默认频率推导与防拉爆规范`:
- 当天 / 近 1~5 天盘中异动 → `period="min"`, `freq="1"` 或 `"5"`
- 近 1~4 周波段细节 → `period="min"`, `freq="30"` 或 `"60"`（或 `daily`）
- 1 个月 ~ 3 年趋势 / 回测 → `period="daily"`（默认，最省额度）
- 3 年以上长周期 / 跨资产对比 → `period="daily"` + `align_series(resample="W"/"M")`
- 明确说明分钟线前置护栏上限（1m ≤ 10天，5/15/30m ≤ 60天，60m ≤ 180天）及多源自动故障切换机制。

- [ ] **Step 2: Add brief hint to `query_stock` / `query_yfinance` / `query_etf` / `query_index` docstrings in `server.py`**

Keep existing tool names, required fields, and core descriptions intact (must pass `test_contract_regression.py`!), only append a one-line frequency guidance note where appropriate.

- [ ] **Step 3: Run contract regression tests**

Run: `uv run pytest tests/test_contract_regression.py tests/test_server.py -v`
Expected: PASS

- [ ] **Step 4: Commit**

```powershell
git add SKILL.md src/local_datasource/server.py
git commit -m "docs(skill,server): add default frequency derivation and preflight guard guidance"
```

---

### Task 12: Full Offline Regression Verification

**Files:**
- Verify all unit & contract regression tests

- [ ] **Step 1: Run all offline tests (excluding any live-network integration tests if marked)**

Run: `uv run pytest tests/test_config.py tests/test_formatters.py tests/test_schema.py tests/test_router.py tests/test_sources.py tests/test_stock.py tests/test_yahoo.py tests/test_etf.py tests/test_index.py tests/test_futures.py tests/test_convertible_bond.py tests/test_fx.py tests/test_global_rates.py tests/test_contract_regression.py tests/test_server.py tests/test_stdio_probe.py -v`
Expected: All tests PASS with 0 failures.

- [ ] **Step 2: Verify clean `git status` and commit any final adjustments**

Run: `git status`
Expected: Clean working tree with all tasks committed.
