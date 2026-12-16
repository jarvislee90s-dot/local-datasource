# tests/test_stock.py
import os
import tempfile

import pandas as pd
import pytest

from local_datasource.providers.stock import query_stock


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_stock_a_share():
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        file_path, preview = query_stock("600519", market="a", start_date="2025-06-01", end_date="2026-06-24", file_path=path)
        assert os.path.exists(file_path)
        assert "Rows:" in preview
    finally:
        os.unlink(path)


def test_query_stock_normalizes_code():
    from local_datasource.providers import stock
    assert stock._normalize_a_code("600519") == "sh600519"
    assert stock._normalize_hk_code("00700") == "00700"
    assert stock._normalize_us_code("AAPL") == "AAPL"


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_resolve_stock_code_by_abbreviation():
    """简称反查:茅台 → 候选含 600519。"""
    from local_datasource.providers.stock import resolve_stock_code
    import pandas as pd
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        file_path, summary = resolve_stock_code(keyword="茅台", file_path=path)
        df = pd.read_csv(file_path)
        assert len(df) >= 1
        assert "600519" in df["代码"].astype(str).values
    finally:
        os.unlink(path)


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_resolve_stock_code_by_full_name():
    """全称反查:贵州茅台酒股份有限公司 → 命中 600519(从新浪关联字段提取)。"""
    from local_datasource.providers.stock import resolve_stock_code
    import pandas as pd
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        file_path, summary = resolve_stock_code(keyword="贵州茅台酒股份有限公司", file_path=path)
        df = pd.read_csv(file_path)
        # 新浪全称搜索从关联字段提取 sh600519
        assert "600519" in df["代码"].astype(str).values
    finally:
        os.unlink(path)


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_resolve_stock_code_non_listed_returns_empty():
    """城投/非上市发行人名称 → 候选为空(非报错)。"""
    from local_datasource.providers.stock import resolve_stock_code
    import pandas as pd
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        file_path, summary = resolve_stock_code(keyword="成都东方广益投资有限公司", file_path=path)
        df = pd.read_csv(file_path)
        # 城投平台未上市,新浪搜不到 → 候选为空(不报错)
        assert len(df) == 0
    finally:
        os.unlink(path)


def test_resolve_stock_code_requires_keyword():
    """缺 keyword 应报错(纯函数)。"""
    from local_datasource.providers import stock
    with pytest.raises(ValueError, match="resolve_stock_code requires keyword"):
        stock.resolve_stock_code(keyword="", file_path="/tmp/x.csv")


def test_query_stock_min_only_supports_a_market():
    """period=min 仅支持 A 股,在发起任何网络请求前就应报错。"""
    from local_datasource.providers.stock import query_stock
    with pytest.raises(ValueError, match="period=min 仅支持 A 股"):
        query_stock("AAPL", market="us", start_date="2026-08-25", end_date="2026-08-27",
                    file_path="/tmp/x.csv", period="min")


def test_query_stock_min_requires_dates():
    from local_datasource.providers.stock import query_stock
    with pytest.raises(ValueError, match="period=min 需提供"):
        query_stock("600519", market="a", start_date="", end_date="",
                    file_path="/tmp/x.csv", period="min")


def test_query_stock_min_happy(monkeypatch, tmp_path):
    from local_datasource.providers import common
    from local_datasource.providers.stock import query_stock

    fake = pd.DataFrame({
        "day": ["2026-08-26 09:31:00", "2026-08-27 09:31:00"],
        "open": [1500.0, 1510.0], "close": [1505.0, 1515.0],
    })
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    file_path, summary = query_stock("600519", market="a",
                                     start_date="2026-08-27", end_date="2026-08-27",
                                     file_path=str(tmp_path / "min.csv"), period="min")
    assert "Rows: 1" in summary


def test_query_stock_min_guard_raises(monkeypatch, tmp_path):
    from local_datasource.providers import common
    from local_datasource.providers.stock import query_stock

    fake = pd.DataFrame({"day": ["2026-08-26 09:31:00"], "open": [1.0], "close": [1.0]})
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    with pytest.raises(ValueError, match="补数"):
        query_stock("600519", market="a", start_date="2026-08-01", end_date="2026-08-27",
                    file_path=str(tmp_path / "min.csv"), period="min")


def test_query_stock_unsupported_period():
    from local_datasource.providers.stock import query_stock
    with pytest.raises(ValueError, match="Unsupported period"):
        query_stock("600519", market="a", start_date="2026-08-25", end_date="2026-08-27",
                    file_path="/tmp/x.csv", period="weekly")


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_stock_min_integration():
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        from local_datasource.providers.stock import query_stock
        _, summary = query_stock("600519", market="a",
                                 start_date="2026-08-25", end_date="2026-08-27",
                                 file_path=path, period="min")
        assert "Rows:" in summary
    finally:
        os.unlink(path)


def test_query_stock_a_daily_falls_back_to_eastmoney_when_sina_fails(monkeypatch, tmp_path):
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail_sina(**kwargs):
        raise ConnectionError("429")

    em_df = pd.DataFrame({
        "日期": ["2026-01-05", "2026-01-06"],
        "开盘": [1500.0, 1510.0],
        "收盘": [1505.0, 1520.0],
        "最高": [1512.0, 1525.0],
        "最低": [1495.0, 1508.0],
        "成交量": [100, 200],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail_sina)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", lambda **kwargs: em_df.copy())

    out_path = str(tmp_path / "a_em.csv")
    file_path, summary = query_stock("600519", market="a", start_date="2026-01-05", end_date="2026-01-06", file_path=out_path)
    assert "Source: eastmoney (fallback)" in summary
    df = pd.read_csv(file_path)
    assert df["volume"].tolist() == [10000, 20000]


def test_query_stock_a_daily_falls_back_to_yahoo_with_adj_note(monkeypatch, tmp_path):
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_tx", _fail)
    monkeypatch.setattr(stock, "fetch_sohu_http_daily", _fail, raising=False)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail, raising=False)

    yahoo_df = pd.DataFrame({
        "date": ["2026-01-05", "2026-01-06"],
        "open": [1500.0, 1510.0],
        "high": [1515.0, 1525.0],
        "low": [1495.0, 1505.0],
        "close": [1510.0, 1520.0],
        "adj close": [1510.0, 1520.0],
        "volume": [100000, 120000],
    })
    monkeypatch.setattr(stock, "fetch_yahoo_daily", lambda *args, **kwargs: yahoo_df.copy(), raising=False)

    out_path = str(tmp_path / "a_yahoo.csv")
    _, summary = query_stock("600519", market="a", start_date="2026-01-05", end_date="2026-01-06", file_path=out_path, adjust="qfq")
    assert "Source: yahoo (fallback, adj≈qfq)" in summary


def test_query_stock_a_min_blocked_by_preflight_guard_before_network(monkeypatch, tmp_path):
    from local_datasource.providers import common
    from local_datasource.providers.router import get_router

    get_router().reset()
    called = False

    def _should_not_call(*args, **kwargs):
        nonlocal called
        called = True
        return pd.DataFrame()

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _should_not_call)

    with pytest.raises(ValueError, match="高频前置护栏"):
        query_stock(
            "600519",
            market="a",
            start_date="2025-01-01",
            end_date="2026-01-01",
            file_path=str(tmp_path / "min_guard.csv"),
            period="min",
            freq="1",
        )
    assert called is False


def test_query_stock_hk_and_us_daily_fallback(monkeypatch, tmp_path):
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    hk_em_df = pd.DataFrame({
        "日期": ["2026-01-05"],
        "开盘": [400.0],
        "收盘": [405.0],
        "最高": [408.0],
        "最低": [398.0],
        "成交量": [1000000],
    })
    monkeypatch.setattr(stock.ak, "stock_hk_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_hk_hist_em", lambda **kwargs: hk_em_df.copy())

    _, hk_summary = query_stock("00700", market="hk", start_date="2026-01-05", end_date="2026-01-05", file_path=str(tmp_path / "hk.csv"))
    assert "Source: eastmoney (fallback)" in hk_summary

    get_router().reset()
    us_yahoo_df = pd.DataFrame({
        "date": ["2026-01-05"],
        "open": [220.0],
        "high": [225.0],
        "low": [219.0],
        "close": [224.0],
        "adj close": [224.0],
        "volume": [5000000],
    })
    monkeypatch.setattr(stock.ak, "stock_us_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_us_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail, raising=False)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", lambda *args, **kwargs: us_yahoo_df.copy(), raising=False)

    _, us_summary = query_stock("AAPL", market="us", start_date="2026-01-05", end_date="2026-01-05", file_path=str(tmp_path / "us.csv"))
    assert "Source: yahoo (fallback" in us_summary
