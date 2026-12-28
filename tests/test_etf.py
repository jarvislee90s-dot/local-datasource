# tests/test_etf.py
import os
import tempfile

import pandas as pd
import pytest

from local_datasource.providers.etf import query_etf
from local_datasource.providers.router import get_router


@pytest.fixture(autouse=True)
def _reset_router():
    get_router().reset()
    yield
    get_router().reset()


def test_normalize_etf_code():
    from local_datasource.providers import etf
    assert etf._normalize_etf_code("510300") == "sh510300"
    assert etf._normalize_etf_code("sh510300") == "sh510300"
    assert etf._normalize_etf_code("159915") == "sz159915"
    assert etf._normalize_etf_code("510300.SH") == "sh510300"
    with pytest.raises(ValueError):
        etf._normalize_etf_code("300300")  # 创业板股票代码不是 ETF
    with pytest.raises(ValueError):
        etf._normalize_etf_code("abc")


def test_query_etf_daily(monkeypatch, tmp_path):
    from local_datasource.providers import etf
    fake = pd.DataFrame({
        "date": ["2026-08-26", "2026-08-27"],
        "open": [4.0, 4.1], "high": [4.2, 4.3], "low": [3.9, 4.0],
        "close": [4.1, 4.2], "volume": [100, 110],
        "amount": [410.0, 462.0], "postVol": [0, 0], "postAmt": [0.0, 0.0],
    })
    monkeypatch.setattr(etf.ak, "fund_etf_hist_sina", lambda symbol: fake.copy())
    _, summary = query_etf(symbol="510300", file_path=str(tmp_path / "e.csv"),
                           period="daily", start_date="2026-08-27", end_date="2026-08-27")
    assert "Rows: 1" in summary


def test_query_etf_min_guard(monkeypatch, tmp_path):
    from local_datasource.providers import common
    fake = pd.DataFrame({"day": ["2026-08-26 09:31:00"], "open": [1.0], "close": [1.0]})
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    with pytest.raises(ValueError, match="补数"):
        query_etf(symbol="510300", file_path=str(tmp_path / "m.csv"),
                  period="min", start_date="2026-08-01", end_date="2026-08-27")


def test_query_etf_min_requires_dates(tmp_path):
    with pytest.raises(ValueError, match="period=min 需提供"):
        query_etf(symbol="510300", file_path=str(tmp_path / "m.csv"), period="min")


def test_query_etf_daily_one_sided_end(monkeypatch, tmp_path):
    """只给 end_date 也应生效,不得返回区间后的数据。"""
    from local_datasource.providers import etf
    fake = pd.DataFrame({
        "date": ["2026-08-26", "2026-08-27"],
        "open": [4.0, 4.1], "high": [4.2, 4.3], "low": [3.9, 4.0],
        "close": [4.1, 4.2], "volume": [100, 110],
    })
    monkeypatch.setattr(etf.ak, "fund_etf_hist_sina", lambda symbol: fake.copy())
    _, summary = query_etf(symbol="510300", file_path=str(tmp_path / "e2.csv"),
                           period="daily", end_date="2026-08-26")
    assert "Rows: 1" in summary


def test_query_etf_unsupported_period(tmp_path):
    with pytest.raises(ValueError, match="Unsupported period"):
        query_etf(symbol="510300", file_path=str(tmp_path / "w.csv"), period="weekly")


def test_normalize_etf_rejects_convertible_bond_codes():
    """110xxx/128xxx 等转债代码不是 ETF,应给明确报错而非 No daily data。"""
    from local_datasource.providers import etf
    with pytest.raises(ValueError, match="Not an ETF code"):
        etf._normalize_etf_code("110038")


def test_normalize_etf_code_prefixed_input_same_digit_rules():
    """带前缀输入与纯数字走同一套数字段校验:股票/转债立即拒绝;前缀写错以数字段为准自动纠正。"""
    from local_datasource.providers import etf
    with pytest.raises(ValueError, match="Not an ETF code"):
        etf._normalize_etf_code("sh600519")  # 股票
    with pytest.raises(ValueError, match="Not an ETF code"):
        etf._normalize_etf_code("sz110038")  # 转债
    assert etf._normalize_etf_code("sz510300") == "sh510300"  # 前缀冲突:数字段为准


def test_query_etf_daily_falls_back_to_eastmoney(monkeypatch, tmp_path):
    from local_datasource.providers import etf

    get_router().reset()

    def _fail_sina(*args, **kwargs):
        raise ConnectionError("429 Too Many Requests")

    em_df = pd.DataFrame({
        "日期": ["2026-08-26", "2026-08-27"],
        "开盘": [4.0, 4.1],
        "收盘": [4.1, 4.2],
        "最高": [4.2, 4.3],
        "最低": [3.9, 4.0],
        "成交量": [100, 110],
        "成交额": [41000.0, 46200.0],
        "涨跌幅": [1.0, 2.44],
        "换手率": [0.5, 0.6],
    })
    monkeypatch.setattr(etf.ak, "fund_etf_hist_sina", _fail_sina)
    monkeypatch.setattr(etf.ak, "fund_etf_hist_em", lambda **kwargs: em_df.copy())

    out_path = tmp_path / "etf_em.csv"
    _, summary = query_etf(
        symbol="510300",
        file_path=str(out_path),
        period="daily",
        start_date="2026-08-26",
        end_date="2026-08-27",
    )
    assert "Source: eastmoney (fallback)" in summary
    assert "Rows: 2" in summary
    written = pd.read_csv(out_path)
    assert list(written["volume"]) == [10000, 11000]


def test_query_etf_min_preflight_guard_blocks_before_network(monkeypatch, tmp_path):
    from local_datasource.providers import common, etf

    get_router().reset()

    def _no_network(*args, **kwargs):
        raise AssertionError("network should not be called when preflight guard blocks")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _no_network)
    monkeypatch.setattr(etf.ak, "fund_etf_hist_min_em", _no_network, raising=False)

    with pytest.raises(ValueError, match="高频前置护栏"):
        query_etf(
            symbol="510300",
            file_path=str(tmp_path / "etf_min.csv"),
            period="min",
            freq="1",
            start_date="2025-01-01",
            end_date="2026-01-01",
        )


def test_query_etf_min_backup_coverage_guard_no_truncated_csv(monkeypatch, tmp_path):
    """ETF 分钟备源仅覆盖尾日时，不静默写截断 CSV，抛出 CoverageError。"""
    from local_datasource.providers import common, etf
    from local_datasource.providers.common import CoverageError

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _fail)
    em_df = pd.DataFrame({
        "时间": ["2026-01-12 09:35:00"],
        "开盘": [4.0], "最高": [4.1], "最低": [3.9], "收盘": [4.05], "成交量": [100],
    })
    monkeypatch.setattr(etf.ak, "fund_etf_hist_min_em", lambda **kwargs: em_df.copy())
    monkeypatch.setattr(etf, "fetch_tencent_http_min", _fail)

    out_path = tmp_path / "etf_min_trunc.csv"
    with pytest.raises(CoverageError, match="补数"):
        query_etf(
            symbol="510300",
            file_path=str(out_path),
            period="min",
            freq="5",
            start_date="2026-01-05",
            end_date="2026-01-12",
        )
    assert not out_path.exists()


def test_query_etf_min_conflicting_slot_switches_and_writes_48_rows(monkeypatch, tmp_path):
    """ETF 5m 同槽冲突切源写 48 行回归（含 server.query_etf MCP 入口）。"""
    from local_datasource import server
    from local_datasource.providers import common, etf

    day = "2026-12-07"
    slots = common.expected_cn_minute_slots(day, day, freq="5")
    assert len(slots) == 48

    clean_sina = pd.DataFrame({
        "day": slots,
        "open": [4.0] * 48,
        "high": [4.1] * 48,
        "low": [3.9] * 48,
        "close": [100.0] * 48,
        "volume": [1000.0] * 48,
    })
    conflict_row = clean_sina.iloc[[0]].copy()
    conflict_row["close"] = 999.0
    conflict_sina = pd.concat([clean_sina, conflict_row], ignore_index=True)

    clean_em = pd.DataFrame({
        "时间": slots,
        "开盘": [4.0] * 48,
        "最高": [4.1] * 48,
        "最低": [3.9] * 48,
        "收盘": [100.0] * 48,
        "成交量": [10.0] * 48,
    })

    em_calls = []

    def _em_clean(**kwargs):
        em_calls.append(1)
        return clean_em.copy()

    def _fail(*args, **kwargs):
        raise ConnectionError("down")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: conflict_sina.copy())
    monkeypatch.setattr(etf.ak, "fund_etf_hist_min_em", _em_clean)
    monkeypatch.setattr(etf, "fetch_tencent_http_min", _fail)

    get_router().reset()
    out_path = tmp_path / "etf_conflict_fallback.csv"
    _, summary = query_etf(
        symbol="510300", file_path=str(out_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert len(em_calls) == 1
    assert "Source: eastmoney (fallback)" in summary
    assert "Rows: 48" in summary
    written = pd.read_csv(out_path)
    assert len(written) == 48
    assert written["datetime"].is_unique
    assert written.loc[written["datetime"] == f"{day} 09:35:00", "close"].iloc[0] == 100.0

    # MCP server.query_etf 入口
    get_router().reset()
    mcp_path = tmp_path / "etf_conflict_mcp.csv"
    mcp_summary = server.query_etf(
        symbol="510300", file_path=str(mcp_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert len(em_calls) == 2
    assert "Source: eastmoney (fallback)" in mcp_summary
    assert "Rows: 48" in mcp_summary
    assert len(pd.read_csv(mcp_path)) == 48

    # 无备源时 MCP 返回 Error calling query_etf: 且不落盘
    monkeypatch.setattr(etf.ak, "fund_etf_hist_min_em", _fail)
    get_router().reset()
    no_backup_path = tmp_path / "etf_conflict_no_backup.csv"
    err_msg = server.query_etf(
        symbol="510300", file_path=str(no_backup_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert err_msg.startswith("Error calling query_etf:")
    assert not no_backup_path.exists()


@pytest.mark.parametrize("bad_close", ["--", float("inf")])
def test_mcp_query_etf_min_invalid_close_switches_and_writes_48_rows(monkeypatch, tmp_path, bad_close):
    """MCP server.query_etf: 5m close 含坏值("--" / inf)时整源拒绝并切源写 48 行；无备源时不落盘。"""
    from local_datasource import server
    from local_datasource.providers import common, etf

    day = "2026-12-07"
    slots = common.expected_cn_minute_slots(day, day, freq="5")
    assert len(slots) == 48

    bad_sina = pd.DataFrame({
        "day": slots,
        "open": [4.0] * 48,
        "high": [4.1] * 48,
        "low": [3.9] * 48,
        "close": [100.0] * 48,
        "volume": [1000.0] * 48,
    })
    bad_sina["close"] = bad_sina["close"].astype(object)
    bad_sina.loc[0, "close"] = bad_close

    clean_em = pd.DataFrame({
        "时间": slots,
        "开盘": [4.0] * 48,
        "最高": [4.1] * 48,
        "最低": [3.9] * 48,
        "收盘": [100.0] * 48,
        "成交量": [10.0] * 48,
    })

    em_calls = []

    def _em_clean(**kwargs):
        em_calls.append(1)
        return clean_em.copy()

    def _fail(*args, **kwargs):
        raise ConnectionError("down")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: bad_sina.copy())
    monkeypatch.setattr(etf.ak, "fund_etf_hist_min_em", _em_clean)
    monkeypatch.setattr(etf, "fetch_tencent_http_min", _fail)

    get_router().reset()
    mcp_path = tmp_path / "etf_bad_close_mcp.csv"
    mcp_summary = server.query_etf(
        symbol="510300", file_path=str(mcp_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert len(em_calls) == 1
    assert "Source: eastmoney (fallback)" in mcp_summary
    assert "Rows: 48" in mcp_summary
    written = pd.read_csv(mcp_path)
    assert len(written) == 48
    assert written.loc[written["datetime"] == f"{day} 09:35:00", "close"].iloc[0] == 100.0

    monkeypatch.setattr(etf.ak, "fund_etf_hist_min_em", _fail)
    get_router().reset()
    no_backup_path = tmp_path / "etf_bad_close_no_backup.csv"
    err_msg = server.query_etf(
        symbol="510300", file_path=str(no_backup_path), period="min", freq="5",
        start_date=day, end_date=day,
    )
    assert err_msg.startswith("Error calling query_etf:")
    assert not no_backup_path.exists()


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_etf_daily_510300_integration():
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        _, summary = query_etf(symbol="510300", file_path=path, period="daily",
                               start_date="2012-05-01", end_date="2012-12-31")
        assert "Rows:" in summary
    finally:
        os.unlink(path)


def test_etf_nav_scale_and_premium(monkeypatch, tmp_path):
    from local_datasource.providers import etf
    from local_datasource.providers.router import get_router

    get_router().reset()

    def fake_nav(symbol, indicator):
        if indicator == "单位净值走势":
            return pd.DataFrame({"净值日期": ["2026-12-24", "2026-12-25"], "单位净值": [4.0, 4.1]})
        return pd.DataFrame({"净值日期": ["2026-12-24", "2026-12-25"], "累计净值": [5.0, 5.1]})

    monkeypatch.setattr(etf.ak, "fund_open_fund_info_em", fake_nav)
    monkeypatch.setattr(
        etf.ak,
        "fund_etf_hist_sina",
        lambda symbol: pd.DataFrame({
            "date": ["2026-12-24", "2026-12-25"],
            "open": [4.0, 4.1], "high": [4.1, 4.2], "low": [3.9, 4.0],
            "close": [4.04, 4.059], "volume": [1000, 1200],
        }),
    )

    nav_path, _ = query_etf(symbol="510300", kind="nav", file_path=str(tmp_path / "nav.csv"))
    assert list(pd.read_csv(nav_path).columns) == ["date", "nav", "acc_nav"]

    prem_path, _ = query_etf(symbol="510300", kind="premium", file_path=str(tmp_path / "prem.csv"))
    prem = pd.read_csv(prem_path)
    assert prem.loc[0, "premium_rate"] == pytest.approx((4.04 - 4.0) / 4.0)
    assert prem.loc[1, "premium_rate"] == pytest.approx((4.059 - 4.1) / 4.1)

    sz_calls = []
    monkeypatch.setattr(
        etf.ak,
        "fund_scale_daily_szse",
        lambda start_date, end_date, symbol="ETF": (
            sz_calls.append((start_date, end_date)),
            pd.DataFrame({"日期": [start_date], "基金代码": ["159915"], "基金简称": ["创业板ETF"], "基金份额": [1000000]}),
        )[1],
    )
    sz_path, _ = query_etf(
        symbol="159915", kind="scale", start_date="2025-01-01", end_date="2025-12-31",
        file_path=str(tmp_path / "sz_scale.csv"),
    )
    assert len(sz_calls) >= 2
    assert len(pd.read_csv(sz_path)) >= 2

    with pytest.raises(ValueError, match="60"):
        query_etf(
            symbol="510300", kind="scale", start_date="2026-01-01", end_date="2026-06-01",
            file_path=str(tmp_path / "sh_too_long.csv"),
        )
    with pytest.raises(ValueError, match="不能晚于"):
        query_etf(
            symbol="510300", kind="nav", start_date="2026-12-25", end_date="2026-12-20",
            file_path=str(tmp_path / "inv.csv"),
        )
