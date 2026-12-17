# tests/test_index.py
import os
import tempfile

import pandas as pd
import pytest

from local_datasource.providers.index import query_index
from local_datasource.providers.router import get_router


@pytest.fixture(autouse=True)
def _reset_router():
    get_router().reset()
    yield
    get_router().reset()


# ---------- 归一化 ----------

def test_normalize_index_code():
    from local_datasource.providers import index
    assert index._normalize_index_code("000852") == ("sh000852", "sina")
    assert index._normalize_index_code("sh000852") == ("sh000852", "sina")
    assert index._normalize_index_code("399001") == ("sz399001", "sina")
    assert index._normalize_index_code("sz399001") == ("sz399001", "sina")
    assert index._normalize_index_code("930050") == ("930050", "csindex")
    assert index._normalize_index_code("sh930050") == ("930050", "csindex")  # 93 系列无视前缀走官网
    with pytest.raises(ValueError):
        index._normalize_index_code("ABC")


# ---------- daily(monkeypatch) ----------

def test_query_index_daily_sina(monkeypatch, tmp_path):
    from local_datasource.providers import index
    fake = pd.DataFrame({
        "date": ["2026-08-26", "2026-08-27"],
        "open": [6000.0, 6010.0], "high": [6050.0, 6060.0],
        "low": [5980.0, 5990.0], "close": [6020.0, 6030.0], "volume": [1, 2],
    })
    monkeypatch.setattr(index.ak, "index_zh_daily_sina", lambda symbol: fake.copy())
    _, summary = query_index(symbol="000852", file_path=str(tmp_path / "i.csv"),
                             period="daily", start_date="2026-08-27", end_date="2026-08-27")
    assert "Rows: 1" in summary


def test_query_index_daily_csindex(monkeypatch, tmp_path):
    from local_datasource.providers import index
    fake = pd.DataFrame({"日期": ["2026-08-26"], "收盘": [1234.5]})
    monkeypatch.setattr(index.ak, "index_hist_csindex",
                        lambda symbol, start_date, end_date: fake.copy())
    _, summary = query_index(symbol="930050", file_path=str(tmp_path / "csi.csv"), period="daily")
    assert "Rows: 1" in summary


def test_query_index_daily_sina_one_sided_start(monkeypatch, tmp_path):
    """只给 start_date 也应生效,不得静默返回全历史。"""
    from local_datasource.providers import index
    fake = pd.DataFrame({
        "date": ["2026-08-26", "2026-08-27"],
        "open": [6000.0, 6010.0], "high": [6050.0, 6060.0],
        "low": [5980.0, 5990.0], "close": [6020.0, 6030.0], "volume": [1, 2],
    })
    monkeypatch.setattr(index.ak, "index_zh_daily_sina", lambda symbol: fake.copy())
    _, summary = query_index(symbol="000852", file_path=str(tmp_path / "i2.csv"),
                             period="daily", start_date="2026-08-27")
    assert "Rows: 1" in summary


def test_query_index_unsupported_period(tmp_path):
    with pytest.raises(ValueError, match="Unsupported period"):
        query_index(symbol="000852", file_path=str(tmp_path / "w.csv"), period="weekly")


def test_normalize_index_code_prefixed_unknown_series():
    from local_datasource.providers import index
    with pytest.raises(ValueError):
        index._normalize_index_code("sh980017")


# ---------- min ----------

def test_query_index_min_csindex_rejected(tmp_path):
    with pytest.raises(ValueError, match="中证系列官网源无分钟数据"):
        query_index(symbol="930050", file_path=str(tmp_path / "m.csv"),
                    period="min", start_date="2026-08-25", end_date="2026-08-27")


def test_query_index_min_guard(monkeypatch, tmp_path):
    from local_datasource.providers import common
    fake = pd.DataFrame({"day": ["2026-08-26 09:31:00"], "open": [1.0], "close": [1.0]})
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    with pytest.raises(ValueError, match="补数"):
        query_index(symbol="000852", file_path=str(tmp_path / "m.csv"),
                    period="min", start_date="2026-08-01", end_date="2026-08-27")


def test_query_index_min_happy(monkeypatch, tmp_path):
    from local_datasource.providers import common

    slots_27 = common.expected_cn_minute_slots("2026-08-27", "2026-08-27", freq="1")
    days = ["2026-08-26 09:31:00"] + slots_27
    fake = pd.DataFrame({
        "day": days,
        "open": [1.0] * len(days), "high": [1.1] * len(days),
        "low": [0.9] * len(days), "close": [1.05] * len(days),
        "volume": [100.0] * len(days),
    })
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    _, summary = query_index(symbol="000852", file_path=str(tmp_path / "m.csv"),
                             period="min", start_date="2026-08-27", end_date="2026-08-27")
    assert "Rows: 240" in summary


def test_query_index_hs_daily_falls_back_to_tencent(monkeypatch, tmp_path):
    from local_datasource.providers import index

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429 Too Many Requests")

    tx_df = pd.DataFrame({
        "date": ["2026-08-26", "2026-08-27"],
        "open": [6000.0, 6010.0],
        "close": [6020.0, 6030.0],
        "high": [6050.0, 6060.0],
        "low": [5980.0, 5990.0],
    })
    monkeypatch.setattr(index.ak, "index_zh_daily_sina", _fail)
    monkeypatch.setattr(index.ak, "index_zh_hist_em", _fail)
    monkeypatch.setattr(index.ak, "index_zh_daily_tx", lambda **kwargs: tx_df.copy())

    out_path = tmp_path / "idx_tx.csv"
    _, summary = query_index(
        symbol="000852",
        file_path=str(out_path),
        period="daily",
        start_date="2026-08-26",
        end_date="2026-08-27",
    )
    assert "Source: tencent (fallback)" in summary
    assert "Rows: 2" in summary
    written = pd.read_csv(out_path)
    assert "volume" in written.columns
    assert list(written["volume"]) == [0.0, 0.0]


def test_query_index_csindex_falls_back_to_eastmoney(monkeypatch, tmp_path):
    from local_datasource.providers import index

    get_router().reset()

    def _fail_csi(*args, **kwargs):
        raise ConnectionError("503 Service Unavailable")

    em_df = pd.DataFrame({
        "日期": ["2026-08-26", "2026-08-27"],
        "开盘": [1200.0, 1210.0],
        "收盘": [1234.5, 1245.0],
        "最高": [1240.0, 1250.0],
        "最低": [1195.0, 1205.0],
        "成交量": [1000, 1100],
        "成交额": [100000.0, 110000.0],
    })
    monkeypatch.setattr(index.ak, "index_hist_csindex", _fail_csi)
    monkeypatch.setattr(index.ak, "index_zh_hist_em", lambda **kwargs: em_df.copy())

    out_path = tmp_path / "idx_csi_em.csv"
    _, summary = query_index(
        symbol="930050",
        file_path=str(out_path),
        period="daily",
        start_date="2026-08-26",
        end_date="2026-08-27",
    )
    assert "Source: eastmoney (fallback)" in summary
    assert "Rows: 2" in summary


def test_query_index_min_preflight_guard_blocks_before_network(monkeypatch, tmp_path):
    from local_datasource.providers import common, index

    get_router().reset()

    def _no_network(*args, **kwargs):
        raise AssertionError("network should not be called when preflight guard blocks")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _no_network)
    monkeypatch.setattr(index.ak, "index_zh_hist_min_em", _no_network, raising=False)

    with pytest.raises(ValueError, match="高频前置护栏"):
        query_index(
            symbol="000852",
            file_path=str(tmp_path / "idx_min.csv"),
            period="min",
            freq="1",
            start_date="2025-01-01",
            end_date="2026-01-01",
        )


def test_query_index_min_backup_coverage_guard_no_truncated_csv(monkeypatch, tmp_path):
    """指数分钟备源仅覆盖尾日时，不静默写截断 CSV，抛出 CoverageError。"""
    from local_datasource.providers import common, index
    from local_datasource.providers.common import CoverageError

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _fail)
    em_df = pd.DataFrame({
        "时间": ["2026-01-12 09:35:00"],
        "开盘": [6000.0], "最高": [6010.0], "最低": [5990.0], "收盘": [6005.0], "成交量": [100],
    })
    monkeypatch.setattr(index.ak, "index_zh_hist_min_em", lambda **kwargs: em_df.copy())
    monkeypatch.setattr(index, "fetch_tencent_http_min", _fail)

    out_path = tmp_path / "idx_min_trunc.csv"
    with pytest.raises(CoverageError, match="补数"):
        query_index(
            symbol="000852",
            file_path=str(out_path),
            period="min",
            freq="5",
            start_date="2026-01-05",
            end_date="2026-01-12",
        )
    assert not out_path.exists()


def test_query_index_min_conflicting_slot_switches_and_writes_48_rows(monkeypatch, tmp_path):
    """指数 5m 同槽冲突切源写 48 行回归（含 server.query_index MCP 入口）。"""
    from local_datasource import server
    from local_datasource.providers import common, index

    day = "2026-12-07"
    slots = common.expected_cn_minute_slots(day, day, freq="5")
    assert len(slots) == 48

    clean_sina = pd.DataFrame({
        "day": slots,
        "open": [6000.0] * 48,
        "high": [6010.0] * 48,
        "low": [5990.0] * 48,
        "close": [100.0] * 48,
        "volume": [1000.0] * 48,
    })
    conflict_row = clean_sina.iloc[[0]].copy()
    conflict_row["close"] = 999.0
    conflict_sina = pd.concat([clean_sina, conflict_row], ignore_index=True)

    clean_em = pd.DataFrame({
        "时间": slots,
        "开盘": [6000.0] * 48,
        "最高": [6010.0] * 48,
        "最低": [5990.0] * 48,
        "收盘": [100.0] * 48,
        "成交量": [1000.0] * 48,
    })

    em_calls = []

    def _em_clean(**kwargs):
        em_calls.append(1)
        return clean_em.copy()

    def _fail(*args, **kwargs):
        raise ConnectionError("down")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: conflict_sina.copy())
    monkeypatch.setattr(index.ak, "index_zh_hist_min_em", _em_clean)
    monkeypatch.setattr(index, "fetch_tencent_http_min", _fail)

    get_router().reset()
    out_path = tmp_path / "idx_conflict_fallback.csv"
    _, summary = query_index(
        symbol="000852", file_path=str(out_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert len(em_calls) == 1
    assert "Source: eastmoney (fallback)" in summary
    assert "Rows: 48" in summary
    written = pd.read_csv(out_path)
    assert len(written) == 48
    assert written["datetime"].is_unique
    assert written.loc[written["datetime"] == f"{day} 09:35:00", "close"].iloc[0] == 100.0

    # MCP server.query_index 入口
    get_router().reset()
    mcp_path = tmp_path / "idx_conflict_mcp.csv"
    mcp_summary = server.query_index(
        symbol="000852", file_path=str(mcp_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert len(em_calls) == 2
    assert "Source: eastmoney (fallback)" in mcp_summary
    assert "Rows: 48" in mcp_summary
    assert len(pd.read_csv(mcp_path)) == 48

    # 无备源时 MCP 返回 Error calling query_index: 且不落盘
    monkeypatch.setattr(index.ak, "index_zh_hist_min_em", _fail)
    get_router().reset()
    no_backup_path = tmp_path / "idx_conflict_no_backup.csv"
    err_msg = server.query_index(
        symbol="000852", file_path=str(no_backup_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert err_msg.startswith("Error calling query_index:")
    assert not no_backup_path.exists()


@pytest.mark.parametrize("bad_close", ["--", float("inf")])
def test_mcp_query_index_min_invalid_close_switches_and_writes_48_rows(monkeypatch, tmp_path, bad_close):
    """MCP server.query_index: 5m close 含坏值("--" / inf)时整源拒绝并切源写 48 行；无备源时不落盘。"""
    from local_datasource import server
    from local_datasource.providers import common, index

    day = "2026-12-07"
    slots = common.expected_cn_minute_slots(day, day, freq="5")
    assert len(slots) == 48

    bad_sina = pd.DataFrame({
        "day": slots,
        "open": [6000.0] * 48,
        "high": [6010.0] * 48,
        "low": [5990.0] * 48,
        "close": [100.0] * 48,
        "volume": [1000.0] * 48,
    })
    bad_sina["close"] = bad_sina["close"].astype(object)
    bad_sina.loc[0, "close"] = bad_close

    clean_em = pd.DataFrame({
        "时间": slots,
        "开盘": [6000.0] * 48,
        "最高": [6010.0] * 48,
        "最低": [5990.0] * 48,
        "收盘": [100.0] * 48,
        "成交量": [1000.0] * 48,
    })

    em_calls = []

    def _em_clean(**kwargs):
        em_calls.append(1)
        return clean_em.copy()

    def _fail(*args, **kwargs):
        raise ConnectionError("down")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: bad_sina.copy())
    monkeypatch.setattr(index.ak, "index_zh_hist_min_em", _em_clean)
    monkeypatch.setattr(index, "fetch_tencent_http_min", _fail)

    get_router().reset()
    mcp_path = tmp_path / "idx_bad_close_mcp.csv"
    mcp_summary = server.query_index(
        symbol="000852", file_path=str(mcp_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert len(em_calls) == 1
    assert "Source: eastmoney (fallback)" in mcp_summary
    assert "Rows: 48" in mcp_summary
    written = pd.read_csv(mcp_path)
    assert len(written) == 48
    assert written.loc[written["datetime"] == f"{day} 09:35:00", "close"].iloc[0] == 100.0

    monkeypatch.setattr(index.ak, "index_zh_hist_min_em", _fail)
    get_router().reset()
    no_backup_path = tmp_path / "idx_bad_close_no_backup.csv"
    err_msg = server.query_index(
        symbol="000852", file_path=str(no_backup_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert err_msg.startswith("Error calling query_index:")
    assert not no_backup_path.exists()


# ---------- 集成 ----------

@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_index_daily_000852_integration():
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        _, summary = query_index(symbol="000852", file_path=path, period="daily",
                                 start_date="2014-10-01", end_date="2014-12-31")
        assert "Rows:" in summary
    finally:
        os.unlink(path)


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_index_daily_csindex_integration():
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        _, summary = query_index(symbol="930050", file_path=path, period="daily",
                                 start_date="2024-01-01", end_date="2024-06-30")
        assert "Rows:" in summary
    finally:
        os.unlink(path)