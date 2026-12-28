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

    slots_27 = common.expected_cn_minute_slots("2026-08-27", "2026-08-27", freq="1")
    days = ["2026-08-26 09:31:00"] + slots_27
    fake = pd.DataFrame({
        "day": days,
        "open": [1500.0] * len(days), "high": [1510.0] * len(days),
        "low": [1495.0] * len(days), "close": [1505.0] * len(days),
        "volume": [100.0] * len(days),
    })
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: fake.copy())
    file_path, summary = query_stock("600519", market="a",
                                     start_date="2026-08-27", end_date="2026-08-27",
                                     file_path=str(tmp_path / "min.csv"), period="min")
    assert "Rows: 240" in summary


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
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("429")))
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
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail, raising=False)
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


def test_query_stock_a_daily_tencent_fallback_volume_is_shares(monkeypatch, tmp_path):
    """A 股腾讯回退（adjust='none' 统一走 fetch_tencent_http_daily，原始 15 手 → 1,500 股）。"""
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_tx", lambda **kwargs: pytest.fail("不应再调用 ak.stock_zh_a_hist_tx"))

    payload = {
        "code": 0,
        "data": {
            "sh600519": {
                "day": [["2026-01-05", "1500.0", "1510.0", "1520.0", "1490.0", "15"]],
            }
        },
    }
    resp = type("Resp", (), {
        "raise_for_status": lambda self: None,
        "json": lambda self: payload,
    })()
    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: resp)

    out_path = tmp_path / "a_tx.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(out_path), adjust="none",
    )
    assert "Source: tencent" in summary
    df = pd.read_csv(file_path)
    assert df["volume"].iloc[0] == 1500


def test_query_stock_a_daily_eastmoney_scales_volume_and_turnover(monkeypatch, tmp_path):
    """A 股东财回退：成交量 * 100 且换手率 / 100。"""
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("429")))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: (_ for _ in ()).throw(ConnectionError("429")))
    em_df = pd.DataFrame({
        "日期": ["2026-01-05"],
        "开盘": [1500.0],
        "收盘": [1510.0],
        "最高": [1520.0],
        "最低": [1490.0],
        "成交量": [15],
        "换手率": [0.36],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", lambda **kwargs: em_df.copy())

    out_path = tmp_path / "a_em_turnover.csv"
    file_path, summary = query_stock("600519", market="a", start_date="2026-01-05", end_date="2026-01-05", file_path=str(out_path))
    assert "Source: eastmoney (fallback)" in summary
    df = pd.read_csv(file_path)
    assert df["volume"].iloc[0] == 1500
    assert df["turnover"].iloc[0] == pytest.approx(0.0036)


def test_query_stock_hk_qfq_skips_tencent_without_qfqday_and_falls_back_to_yahoo(monkeypatch, tmp_path):
    """港股 adjust='qfq' 时腾讯 HTTP 只返回 day 无 qfqday → 跳过腾讯并切到 Yahoo，不静默写出未复权价。"""
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_hk_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_hk_hist_em", _fail)

    payload_only_day = {
        "code": 0,
        "data": {
            "hk00700": {
                "day": [["2026-01-05", "400.0", "405.0", "408.0", "398.0", "10000"]]
            }
        },
    }
    resp = type("Resp", (), {
        "raise_for_status": lambda self: None,
        "json": lambda self: payload_only_day,
    })()
    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: resp)

    yahoo_df = pd.DataFrame({
        "date": ["2026-01-05"],
        "open": [390.0],
        "high": [395.0],
        "low": [388.0],
        "close": [392.0],
        "volume": [100000],
    })
    monkeypatch.setattr(stock, "fetch_yahoo_daily", lambda *a, **kw: yahoo_df.copy())

    out_path = tmp_path / "hk_qfq.csv"
    file_path, summary = query_stock("00700", market="hk", start_date="2026-01-05", end_date="2026-01-05", file_path=str(out_path), adjust="qfq")
    assert "Source: yahoo (fallback, adj≈qfq)" in summary
    df = pd.read_csv(file_path)
    assert df["close"].iloc[0] == 392.0


def test_query_stock_yahoo_receives_auto_adjust_and_no_adj_close_required(monkeypatch, tmp_path):
    """Yahoo 股票备源：yf.download 收到显式 auto_adjust=True (qfq) 且不要求 Adj Close 列。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_sohu_http_daily", _fail)

    captured = {}

    def fake_download(ticker, **kwargs):
        captured["kwargs"] = kwargs
        return pd.DataFrame(
            {"Open": [1500.0], "High": [1515.0], "Low": [1495.0], "Close": [1510.0], "Volume": [100000]},
            index=pd.to_datetime(["2026-01-05"]),
        ).rename_axis("Date")

    monkeypatch.setattr(common.yf, "download", fake_download)

    out_path = tmp_path / "a_yf_auto.csv"
    file_path, summary = query_stock("600519", market="a", start_date="2026-01-05", end_date="2026-01-05", file_path=str(out_path), adjust="qfq")
    assert captured["kwargs"]["auto_adjust"] is True
    assert "Source: yahoo (fallback, adj≈qfq)" in summary
    df = pd.read_csv(file_path)
    assert df["close"].iloc[0] == 1510.0


def test_query_stock_a_min_coverage_fallback_to_eastmoney(monkeypatch, tmp_path):
    """新浪仅覆盖尾日(CoverageError)，东财覆盖完整区间 → 成功切到东财并写出完整区间。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    sina_df = pd.DataFrame({
        "day": ["2026-01-12 09:31:00"],
        "open": [1500.0], "close": [1505.0],
    })
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: sina_df.copy())

    em_times = common.expected_cn_minute_slots("2026-01-05", "2026-01-12", freq="5")
    em_df = pd.DataFrame({
        "时间": em_times,
        "开盘": [1490.0] * len(em_times),
        "最高": [1495.0] * len(em_times),
        "最低": [1488.0] * len(em_times),
        "收盘": [1492.0] * len(em_times),
        "成交量": [10] * len(em_times),
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", lambda **kwargs: em_df.copy())

    out_path = tmp_path / "min_em.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-01-05", end_date="2026-01-12",
        file_path=str(out_path), period="min", freq="5",
    )
    assert "Source: eastmoney (fallback)" in summary
    df = pd.read_csv(file_path)
    assert len(df) == len(em_times)
    assert df["datetime"].iloc[0].startswith("2026-01-05")


def test_query_stock_a_min_all_sources_fail_reraises_coverage_without_writing_csv(monkeypatch, tmp_path):
    """新浪 429，东财失败，腾讯仅覆盖尾日(CoverageError)，Baostock 失败 → 抛 CoverageError 且不写出截断 CSV。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.common import CoverageError
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)

    tx_df = pd.DataFrame({
        "datetime": ["2026-01-12 09:35:00"],
        "open": [1500.0], "close": [1505.0], "high": [1506.0], "low": [1499.0], "volume": [100],
    })
    monkeypatch.setattr(stock, "fetch_tencent_http_min", lambda *a, **kw: tx_df.copy())
    monkeypatch.setattr(stock, "fetch_baostock_min", _fail)

    out_path = tmp_path / "min_fail.csv"
    with pytest.raises(CoverageError, match="补数"):
        query_stock(
            "600519", market="a", start_date="2026-01-05", end_date="2026-01-12",
            file_path=str(out_path), period="min", freq="5",
        )
    assert not out_path.exists()


def test_query_stock_a_min_weekend_start_does_not_false_coverage_error(monkeypatch, tmp_path):
    """请求 2026-01-10(周六) ~ 2026-01-12(周一)，数据源覆盖 2026-01-12 完整 48 根 → 不误报 CoverageError。"""
    from local_datasource.providers import common
    from local_datasource.providers.router import get_router

    get_router().reset()

    sina_df = _make_5m_day_bars("2026-01-12").rename(columns={"datetime": "day"})
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: sina_df.copy())

    out_path = tmp_path / "min_weekend.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-01-10", end_date="2026-01-12",
        file_path=str(out_path), period="min", freq="5",
    )
    assert "Rows: 48" in summary
    assert out_path.exists()


def test_query_stock_us_eastmoney_sends_market_prefixed_secid(monkeypatch, tmp_path):
    """美股日线切到东财时，传入带市场前缀的 secid（如 105.AAPL）而非裸 AAPL。"""
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    get_router().reset()
    called_symbols = []

    monkeypatch.setattr(
        stock.ak,
        "stock_us_hist_sina",
        lambda **kwargs: (_ for _ in ()).throw(ConnectionError("429")),
    )

    def fake_em_us(symbol, period, start_date, end_date, adjust):
        called_symbols.append(symbol)
        if symbol == "105.AAPL":
            return pd.DataFrame({
                "日期": ["2026-01-05"],
                "开盘": [220.0],
                "最高": [225.0],
                "最低": [219.0],
                "收盘": [224.0],
                "成交量": [5000000],
                "换手率": [0.42],
            })
        return pd.DataFrame()

    monkeypatch.setattr(stock.ak, "stock_us_hist_em", fake_em_us, raising=False)

    out_path = tmp_path / "us_em.csv"
    file_path, summary = query_stock(
        "AAPL", market="us", start_date="2026-01-05", end_date="2026-01-05", file_path=str(out_path),
    )
    assert called_symbols == ["105.AAPL"]
    assert "Source: eastmoney (fallback)" in summary
    df = pd.read_csv(file_path)
    assert df["turnover"].iloc[0] == pytest.approx(0.0042)


def test_query_stock_a_qfq_uses_tencent_http_qfqday_not_unadjusted_day(monkeypatch, tmp_path):
    """A 股 adjust='qfq' 切到腾讯时，必须走 fetch_tencent_http_daily 读取 qfqday(70.0)，绝不能把 day(100.0) 当复权返回。"""
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_tx", lambda **kwargs: pytest.fail("qfq 不应调用有 bug 的 ak.stock_zh_a_hist_tx"))

    payload = {
        "code": 0,
        "data": {
            "sh600519": {
                "day": [["2026-01-05", "100.0", "100.0", "101.0", "99.0", "100"]],
                "qfqday": [["2026-01-05", "70.0", "70.0", "71.0", "69.0", "100"]],
            }
        },
    }
    resp = type("Resp", (), {
        "raise_for_status": lambda self: None,
        "json": lambda self: payload,
    })()
    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: resp)

    out_path = tmp_path / "a_tx_qfq.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(out_path), adjust="qfq",
    )
    assert "Source: tencent" in summary
    df = pd.read_csv(file_path)
    assert df["close"].iloc[0] == pytest.approx(70.0)
    assert df["volume"].iloc[0] == 10000


def test_query_stock_hk_and_us_sina_qfq_passthrough_and_us_hfq_skips_unsupported(monkeypatch, tmp_path):
    """港股/美股新浪 qfq 透传 adjust='qfq'；美股 hfq 跳过不支持 hfq 的新浪/Yahoo/Stooq，切到东财。"""
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    # 1. 港股新浪 qfq 透传
    get_router().reset()
    hk_calls = []

    def fake_hk_sina(symbol, adjust=""):
        hk_calls.append((symbol, adjust))
        return pd.DataFrame({
            "date": ["2026-01-05"],
            "open": [70.0], "high": [71.0], "low": [69.0], "close": [70.0], "volume": [1000],
        })

    monkeypatch.setattr(stock.ak, "stock_hk_hist_sina", fake_hk_sina)
    hk_path, hk_summary = query_stock(
        "00700", market="hk", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(tmp_path / "hk_sina_qfq.csv"), adjust="qfq",
    )
    assert hk_calls == [("00700", "qfq")]
    assert pd.read_csv(hk_path)["close"].iloc[0] == pytest.approx(70.0)

    # 2. 美股新浪 qfq 透传
    get_router().reset()
    us_calls = []

    def fake_us_sina(symbol, adjust=""):
        us_calls.append((symbol, adjust))
        return pd.DataFrame({
            "date": ["2026-01-05"],
            "open": [70.0], "high": [71.0], "low": [69.0], "close": [70.0], "volume": [1000],
        })

    monkeypatch.setattr(stock.ak, "stock_us_hist_sina", fake_us_sina)
    us_path, us_summary = query_stock(
        "AAPL", market="us", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(tmp_path / "us_sina_qfq.csv"), adjust="qfq",
    )
    assert us_calls == [("AAPL", "qfq")]
    assert pd.read_csv(us_path)["close"].iloc[0] == pytest.approx(70.0)

    # 3. 美股 hfq：新浪/Yahoo/Stooq 均不加入候选，切到东财
    get_router().reset()
    monkeypatch.setattr(stock.ak, "stock_us_hist_sina", lambda **kw: pytest.fail("hfq 不应调用新浪"))
    monkeypatch.setattr(stock, "fetch_yahoo_daily", lambda *a, **kw: pytest.fail("hfq 不应调用 Yahoo"))
    monkeypatch.setattr(stock, "fetch_stooq_daily", lambda *a, **kw: pytest.fail("hfq 不应调用 Stooq"))
    monkeypatch.setattr(stock.ak, "stock_us_hist_em", lambda **kw: pd.DataFrame({
        "日期": ["2026-01-05"],
        "开盘": [300.0], "最高": [305.0], "最低": [298.0], "收盘": [302.0],
        "成交量": [1000], "换手率": [0.5],
    }), raising=False)

    hfq_path, hfq_summary = query_stock(
        "AAPL", market="us", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(tmp_path / "us_hfq.csv"), adjust="hfq",
    )
    assert "Source: eastmoney" in hfq_summary
    assert pd.read_csv(hfq_path)["close"].iloc[0] == pytest.approx(302.0)


def test_query_stock_a_min_same_day_start_truncation_falls_back_to_baostock(monkeypatch, tmp_path):
    """同日起点截断：请求 2026-12-07 ~ 2026-12-09，腾讯只回 12-07 14:55 一根 → 拒绝腾讯并切到 Baostock。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)

    tx_df = pd.DataFrame({
        "datetime": ["2026-12-07 14:55:00", "2026-12-09 15:00:00"],
        "open": [10.0, 10.2], "high": [10.1, 10.3], "low": [9.9, 10.1], "close": [10.0, 10.2], "volume": [100, 100],
    })
    monkeypatch.setattr(stock, "fetch_tencent_http_min", lambda *a, **kw: tx_df.copy())

    bs_called = []

    def fake_bs_min(symbol, freq, start_date, end_date, adjust="none"):
        bs_called.append((symbol, start_date, end_date))
        return pd.concat([
            _make_5m_day_bars("2026-12-07"),
            _make_5m_day_bars("2026-12-08"),
            _make_5m_day_bars("2026-12-09"),
        ], ignore_index=True)

    monkeypatch.setattr(stock, "fetch_baostock_min", fake_bs_min)

    out_path = tmp_path / "min_same_day_trunc.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), period="min", freq="5",
    )
    assert len(bs_called) == 1
    assert "Source: baostock (fallback)" in summary
    df = pd.read_csv(file_path)
    assert len(df) == 144
    assert df["datetime"].iloc[0] == "2026-12-07 09:35:00"
    assert df["datetime"].iloc[-1] == "2026-12-09 15:00:00"


def test_query_stock_a_min_tail_gap_falls_back_and_reraises_if_all_fail(monkeypatch, tmp_path):
    """尾部缺段：请求 2026-12-07 ~ 2026-12-09，腾讯仅覆盖 12-07 → 切到 Baostock；若全源均尾缺则抛 CoverageError 不写 CSV。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.common import CoverageError
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)

    tx_df = _make_5m_day_bars("2026-12-07")
    monkeypatch.setattr(stock, "fetch_tencent_http_min", lambda *a, **kw: tx_df.copy())

    bs_full_df = pd.concat([
        _make_5m_day_bars("2026-12-07"),
        _make_5m_day_bars("2026-12-08"),
        _make_5m_day_bars("2026-12-09"),
    ], ignore_index=True)
    monkeypatch.setattr(stock, "fetch_baostock_min", lambda *a, **kw: bs_full_df.copy())

    out_ok = tmp_path / "min_tail_ok.csv"
    _, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_ok), period="min", freq="5",
    )
    assert "Source: baostock (fallback)" in summary
    assert len(pd.read_csv(out_ok)) == 144

    # 全源均尾缺 → 抛 CoverageError 且不写 CSV
    get_router().reset()
    monkeypatch.setattr(stock, "fetch_baostock_min", lambda *a, **kw: tx_df.copy())
    out_fail = tmp_path / "min_tail_fail.csv"
    with pytest.raises(CoverageError, match="补数"):
        query_stock(
            "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
            file_path=str(out_fail), period="min", freq="5",
        )
    assert not out_fail.exists()


def test_query_stock_a_min_weekend_tail_does_not_false_coverage_error(monkeypatch, tmp_path):
    """正常周末休市：请求 2026-12-07(周一) ~ 2026-12-13(周日)，12-07~12-11 每日完整覆盖 → 正常通过不误报。"""
    from local_datasource.providers import common
    from local_datasource.providers.router import get_router

    get_router().reset()
    sina_df = pd.concat([
        _make_5m_day_bars(d)
        for d in ("2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11")
    ], ignore_index=True).rename(columns={"datetime": "day"})
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: sina_df.copy())

    out_path = tmp_path / "min_weekend_tail.csv"
    _, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-13",
        file_path=str(out_path), period="min", freq="5",
    )
    assert f"Rows: {len(sina_df)}" in summary
    assert out_path.exists()


def _make_5m_day_bars(day_str: str, base_price: float = 10.0) -> pd.DataFrame:
    """生成单个交易日完整的 48 根 5 分钟 K 线（09:35~11:30, 13:05~15:00）。"""
    am = pd.date_range(f"{day_str} 09:35:00", f"{day_str} 11:30:00", freq="5min")
    pm = pd.date_range(f"{day_str} 13:05:00", f"{day_str} 15:00:00", freq="5min")
    times = [t.strftime("%Y-%m-%d %H:%M:%S") for t in am] + [t.strftime("%Y-%m-%d %H:%M:%S") for t in pm]
    n = len(times)
    return pd.DataFrame({
        "datetime": times,
        "open": [base_price] * n,
        "high": [base_price + 0.1] * n,
        "low": [base_price - 0.1] * n,
        "close": [base_price + 0.05] * n,
        "volume": [1000.0] * n,
    })


def test_query_stock_a_min_missing_middle_day_falls_back_to_baostock(monkeypatch, tmp_path):
    """中间整日缺失：请求 12-07~12-09 (5m)，腾讯仅返回 7日48根+9日48根(缺8日) → 拒绝腾讯并切到 Baostock 写出 144 根。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("sina down")))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("em down")))

    tx_df = pd.concat([_make_5m_day_bars("2026-12-07"), _make_5m_day_bars("2026-12-09")], ignore_index=True)
    bs_df = pd.concat([
        _make_5m_day_bars("2026-12-07"),
        _make_5m_day_bars("2026-12-08"),
        _make_5m_day_bars("2026-12-09"),
    ], ignore_index=True)

    monkeypatch.setattr(stock, "fetch_tencent_http_min", lambda *a, **kw: tx_df.copy())
    monkeypatch.setattr(stock, "fetch_baostock_min", lambda *a, **kw: bs_df.copy())

    out_path = tmp_path / "min_middle_gap.csv"
    _, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), period="min", freq="5",
    )
    assert "Rows: 144" in summary
    assert "Source: baostock (fallback)" in summary
    assert len(pd.read_csv(out_path)) == 144


def test_query_stock_a_min_national_holiday_passes(monkeypatch, tmp_path):
    """2026 国庆法定休市放行：请求 2026-10-01 ~ 2026-10-08 (freq='5')，提供 10-08 完整 48 根 → 正常通过。"""
    from local_datasource.providers import common
    from local_datasource.providers.router import get_router

    get_router().reset()
    oct_df = _make_5m_day_bars("2026-10-08").rename(columns={"datetime": "day"})
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: oct_df.copy())

    out_path = tmp_path / "min_oct_holiday.csv"
    _, summary = query_stock(
        "600519", market="a", start_date="2026-10-01", end_date="2026-10-08",
        file_path=str(out_path), period="min", freq="5",
    )
    assert "Rows: 48" in summary
    assert out_path.exists()


def test_query_stock_a_none_skips_tencent_with_only_qfqday_and_falls_back_to_sohu(monkeypatch, tmp_path):
    """A 股 adjust='none' 时腾讯只返回 qfqday=70 → 跳过腾讯切到搜狐，绝不把 70 当原价写入 CSV。"""
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)

    payload_only_qfq = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [["2026-01-05", "70.0", "70.0", "71.0", "69.0", "15"]],
            }
        },
    }
    resp = type("Resp", (), {
        "raise_for_status": lambda self: None,
        "json": lambda self: payload_only_qfq,
    })()
    monkeypatch.setattr(sources.requests, "get", lambda *a, **kw: resp)

    sohu_df = pd.DataFrame({
        "date": ["2026-01-05"],
        "open": [1500.0], "close": [1510.0], "low": [1490.0], "high": [1520.0], "volume": [15],
    })
    monkeypatch.setattr(stock, "fetch_sohu_http_daily", lambda *a, **kw: sohu_df.copy())

    out_path = tmp_path / "a_none_sohu.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(out_path), adjust="none",
    )
    assert "Source: sohu (fallback)" in summary
    df = pd.read_csv(file_path)
    assert df["close"].iloc[0] == pytest.approx(1510.0)


def test_query_stock_a_min_first_day_1025_truncation_falls_back_to_baostock(monkeypatch, tmp_path):
    """首日 10:25:00 截断(freq='5')：腾讯首日从 10:25:00 开始 → 拒绝腾讯并切到 Baostock。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)

    tx_df = pd.DataFrame({
        "datetime": ["2026-12-07 10:25:00", "2026-12-09 15:00:00"],
        "open": [10.0, 10.2], "high": [10.1, 10.3], "low": [9.9, 10.1], "close": [10.0, 10.2], "volume": [100, 100],
    })
    monkeypatch.setattr(stock, "fetch_tencent_http_min", lambda *a, **kw: tx_df.copy())

    bs_df = pd.concat([
        _make_5m_day_bars("2026-12-07"),
        _make_5m_day_bars("2026-12-08"),
        _make_5m_day_bars("2026-12-09"),
    ], ignore_index=True)
    monkeypatch.setattr(stock, "fetch_baostock_min", lambda *a, **kw: bs_df.copy())

    out_path = tmp_path / "min_1025_trunc.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), period="min", freq="5",
    )
    assert "Source: baostock (fallback)" in summary
    assert pd.read_csv(file_path)["datetime"].iloc[0] == "2026-12-07 09:35:00"


def test_query_stock_a_min_closed_tail_0935_truncation_falls_back_to_baostock(monkeypatch, tmp_path):
    """已收盘尾日只回 09:35:00(freq='5')：7、8 日完整但 9 日只回 09:35:00 → 拒绝腾讯并切到 Baostock。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)

    tx_df = pd.concat([
        _make_5m_day_bars("2026-12-07"),
        _make_5m_day_bars("2026-12-08"),
        _make_5m_day_bars("2026-12-09").iloc[:1],
    ], ignore_index=True)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", lambda *a, **kw: tx_df.copy())

    bs_df = pd.concat([
        _make_5m_day_bars("2026-12-07"),
        _make_5m_day_bars("2026-12-08"),
        _make_5m_day_bars("2026-12-09"),
    ], ignore_index=True)
    monkeypatch.setattr(stock, "fetch_baostock_min", lambda *a, **kw: bs_df.copy())

    out_path = tmp_path / "min_0935_tail_trunc.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), period="min", freq="5",
    )
    assert "Source: baostock (fallback)" in summary
    assert pd.read_csv(file_path)["datetime"].iloc[-1] == "2026-12-09 15:00:00"


def test_query_stock_a_min_intraday_live_passes_without_false_coverage_error(monkeypatch, tmp_path):
    """盘中实时查询放行：end_date == today 且当前时间为 10:30:00，数据到 10:30:00 → 正常通过不误报。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers import common
    from local_datasource.providers.router import get_router

    get_router().reset()
    cn_tz = timezone(timedelta(hours=8))
    live_now = lambda: real_datetime(2026, 12, 9, 10, 30, 0, tzinfo=cn_tz)
    monkeypatch.setattr(common, "cn_now", live_now)

    slots = common.expected_cn_minute_slots("2026-12-07", "2026-12-09", freq="5", now_fn=live_now)
    sina_df = pd.DataFrame({
        "day": slots,
        "open": [10.0] * len(slots),
        "high": [10.1] * len(slots),
        "low": [9.9] * len(slots),
        "close": [10.05] * len(slots),
        "volume": [100] * len(slots),
    })
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda symbol, period, adjust: sina_df.copy())

    out_path = tmp_path / "min_intraday_live.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), period="min", freq="5",
    )
    assert f"Rows: {len(slots)}" in summary
    assert pd.read_csv(file_path)["datetime"].iloc[-1] == "2026-12-09 10:30:00"


def test_query_stock_tencent_out_of_window_middle_page_switches_and_preserves_prices(monkeypatch, tmp_path):
    """腾讯中页错窗返回2022数据：场景A切源到baostock且收盘价严格保持[101,...,103]；场景B全源失败且不落盘。"""
    from local_datasource.providers import common, sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    def fake_tencent_get(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        seg_start = param.split(",")[2]
        if seg_start == "2022-01-01":
            rows = [["2022-01-04", "101.0", "101.0", "102.0", "100.0", "1000"]]
        elif seg_start == "2024-01-01":
            # 中页(2024-2025)错窗返回 2022-01-04:999
            rows = [["2022-01-04", "999.0", "999.0", "999.0", "999.0", "9999"]]
        else:
            rows = [["2026-01-05", "103.0", "103.0", "104.0", "102.0", "1000"]]
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh600519": {"qfqday": rows}}},
        })()

    monkeypatch.setattr(sources.requests, "get", fake_tencent_get)

    verified_2025_days = [
        d.strftime("%Y-%m-%d")
        for d in pd.date_range("2025-01-01", "2025-12-31", freq="D")
        if common.is_cn_trading_day(d)
    ]
    bs_dates = ["2022-01-04", "2024-01-02"] + verified_2025_days + ["2026-01-05"]
    bs_closes = [101.0, 102.0] + [102.5] * len(verified_2025_days) + [103.0]
    bs_df = pd.DataFrame({
        "date": bs_dates,
        "open": bs_closes,
        "high": [c + 1.0 for c in bs_closes],
        "low": [c - 1.0 for c in bs_closes],
        "close": bs_closes,
        "volume": [100000.0] * len(bs_dates),
    })
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_df.copy())

    # 场景 A：切源到 baostock，CSV 含完整已核实交易日且首/中/尾收盘价严格为 101.0 / 102.0 / 103.0
    get_router().reset()
    out_ok = tmp_path / "out_of_window_ok.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2022-01-01", end_date="2026-01-05",
        file_path=str(out_ok), adjust="qfq",
    )
    assert "Source: baostock (fallback)" in summary
    df = pd.read_csv(file_path)
    assert len(df) == len(bs_dates)
    assert df["close"].iloc[0] == 101.0
    assert df["close"].iloc[1] == 102.0
    assert df["close"].iloc[-1] == 103.0

    # 场景 B：所有备源均不可用 -> 抛异常且目标 CSV 不存在（不落盘）
    get_router().reset()
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)
    out_fail = tmp_path / "out_of_window_fail.csv"
    with pytest.raises(Exception):
        query_stock(
            "600519", market="a", start_date="2022-01-01", end_date="2026-01-05",
            file_path=str(out_fail), adjust="qfq",
        )
    assert not out_fail.exists()


def test_query_stock_tencent_empty_first_middle_last_segments_all_rejected(monkeypatch, tmp_path):
    """已上市标的分别空首段、空中段、空尾段，均拒绝腾讯并切源到 baostock。"""
    from local_datasource.providers import common, sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    verified_2025_days = [
        d.strftime("%Y-%m-%d")
        for d in pd.date_range("2025-01-01", "2025-12-31", freq="D")
        if common.is_cn_trading_day(d)
    ]
    bs_dates = ["2022-01-04", "2024-01-02"] + verified_2025_days + ["2026-01-05"]
    bs_closes = [10.0, 11.0] + [11.5] * len(verified_2025_days) + [12.0]
    bs_df = pd.DataFrame({
        "date": bs_dates,
        "open": bs_closes,
        "high": [c + 0.5 for c in bs_closes],
        "low": [c - 0.5 for c in bs_closes],
        "close": bs_closes,
        "volume": [1000.0] * len(bs_dates),
    })
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_df.copy())

    for empty_seg in ("2022-01-01", "2024-01-01", "2026-01-01"):
        get_router().reset()

        def fake_get(url, params=None, headers=None, timeout=None, _empty=empty_seg):
            seg_start = (params or {}).get("param", "").split(",")[2]
            if seg_start == _empty:
                rows = []
            elif seg_start == "2022-01-01":
                rows = [["2022-01-04", "10.0", "10.0", "10.5", "9.5", "100"]]
            elif seg_start == "2024-01-01":
                rows = [["2024-01-02", "11.0", "11.0", "11.5", "10.5", "100"]]
            else:
                rows = [["2026-01-05", "12.0", "12.0", "12.5", "11.5", "100"]]
            return type("Resp", (), {
                "raise_for_status": lambda self: None,
                "json": lambda self: {"code": 0, "data": {"sh600519": {"qfqday": rows}}},
            })()

        monkeypatch.setattr(sources.requests, "get", fake_get)
        out_path = tmp_path / f"empty_{empty_seg}.csv"
        _, summary = query_stock(
            "600519", market="a", start_date="2022-01-01", end_date="2026-01-05",
            file_path=str(out_path), adjust="qfq",
        )
        assert "Source: baostock (fallback)" in summary
        assert len(pd.read_csv(out_path)) == len(bs_dates)


def test_query_stock_cambricon_pre_ipo_empty_page_allowed(monkeypatch, tmp_path):
    """688256.SH + listing_date='2020-07-20' 查 2018-01-01~2022-12-31：2018-19 空页放行，命中 tencent。"""
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)

    def fake_get(url, params=None, headers=None, timeout=None):
        seg_start = (params or {}).get("param", "").split(",")[2]
        assert not seg_start.startswith("2018-"), "2018-19 上市前分段不应发出腾讯请求"
        if seg_start == "2020-07-20":
            rows = [["2020-07-20", "250.0", "212.4", "295.0", "205.0", "10000"]]
        else:
            rows = [["2022-01-04", "95.0", "96.0", "97.0", "94.0", "5000"]]
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh688256": {"qfqday": rows}}},
        })()

    monkeypatch.setattr(sources.requests, "get", fake_get)

    out_path = tmp_path / "cambricon_pre_ipo.csv"
    file_path, summary = query_stock(
        "688256", market="a", start_date="2018-01-01", end_date="2022-12-31",
        file_path=str(out_path), adjust="qfq", listing_date="2020-07-20",
    )
    assert "Source: tencent" in summary
    df = pd.read_csv(file_path)
    assert df["date"].tolist() == ["2020-07-20", "2022-01-04"]
    assert df["close"].tolist() == [212.4, 96.0]


def test_query_stock_tencent_intra_page_price_conflict_switches_source(monkeypatch, tmp_path):
    """单页内同日价格冲突不静默 keep='last'，立即抛 SchemaDriftError 并切源到 baostock。"""
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    payload_conflict = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-01-05", "1500.0", "1510.0", "1520.0", "1490.0", "10000"],
                    ["2026-01-05", "1500.0", "9999.0", "1520.0", "1490.0", "10000"],
                ]
            }
        },
    }
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: payload_conflict,
        })(),
    )

    bs_df = pd.DataFrame({
        "date": ["2026-01-05"],
        "open": [1500.0], "high": [1520.0], "low": [1490.0], "close": [1510.0], "volume": [1000000.0],
    })
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_df.copy())

    out_path = tmp_path / "intra_conflict.csv"
    file_path, summary = query_stock(
        "600519", market="a", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(out_path), adjust="qfq",
    )
    assert "Source: baostock (fallback)" in summary
    assert get_router().is_in_cooldown("tencent") is True
    df = pd.read_csv(file_path)
    assert len(df) == 1
    assert df["close"].iloc[0] == pytest.approx(1510.0)


def test_query_stock_a_min_afternoon_gap_and_duplicate_padding(monkeypatch, tmp_path):
    """5m 午后缺段与重复凑数：缺下午 23 根或重复 15:00 凑满 48 行均必须拒绝并切源，全源缺则不落盘。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.common import CoverageError
    from local_datasource.providers.router import get_router

    day = "2026-12-07"
    full_48 = _make_5m_day_bars(day)
    # 完整上午 24 根 + 15:00 (共 25 根，缺下午 23 根)
    am_plus_1500 = pd.concat([full_48.iloc[:24], full_48.iloc[[-1]]], ignore_index=True)
    assert len(am_plus_1500) == 25
    # 25 个唯一槽 + 23 条重复 15:00 凑满 48 行
    padded_48 = pd.concat([am_plus_1500] + [full_48.iloc[[-1]]] * 23, ignore_index=True)
    assert len(padded_48) == 48

    # 1) 完整 48 根通过
    get_router().reset()
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: full_48.rename(columns={"datetime": "day"}))
    ok_path = tmp_path / "ok_48.csv"
    _, summary_ok = query_stock(
        "600519", market="a", start_date=day, end_date=day,
        file_path=str(ok_path), period="min", freq="5",
    )
    assert "Rows: 48" in summary_ok
    assert len(pd.read_csv(ok_path)) == 48

    # 2) 新浪返回 25 根(缺下午 23 根)，东财/腾讯失败 → 切到 Baostock 并写出 48 根
    get_router().reset()
    bs_calls = []

    def _fail(*a, **kw):
        raise ConnectionError("down")

    def _bs_full(*a, **kw):
        bs_calls.append(1)
        return full_48.copy()

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: am_plus_1500.rename(columns={"datetime": "day"}))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _bs_full)

    gap_path = tmp_path / "gap_fallback.csv"
    _, summary_gap = query_stock(
        "600519", market="a", start_date=day, end_date=day,
        file_path=str(gap_path), period="min", freq="5",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in summary_gap
    assert len(pd.read_csv(gap_path)) == 48

    # 3) 重复凑满 48 行(25 唯一 + 23 重复 15:00) → 依然拒绝并切到 Baostock
    get_router().reset()
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: padded_48.rename(columns={"datetime": "day"}))
    pad_path = tmp_path / "padded_fallback.csv"
    _, summary_pad = query_stock(
        "600519", market="a", start_date=day, end_date=day,
        file_path=str(pad_path), period="min", freq="5",
    )
    assert len(bs_calls) == 2
    assert "Source: baostock (fallback)" in summary_pad
    assert len(pd.read_csv(pad_path)) == 48

    # 4) 全源都有同一午后缺口 → 抛 CoverageError 且目标 CSV 不落盘
    get_router().reset()
    monkeypatch.setattr(stock, "fetch_baostock_min", lambda *a, **kw: am_plus_1500.copy())
    all_gap_path = tmp_path / "all_gap_fail.csv"
    with pytest.raises(CoverageError, match="补数"):
        query_stock(
            "600519", market="a", start_date=day, end_date=day,
            file_path=str(all_gap_path), period="min", freq="5",
        )
    assert not all_gap_path.exists()


def test_query_stock_a_min_premarket_0840_accepts_yesterday_without_today(monkeypatch, tmp_path):
    """北京时间 08:40 盘前查询 昨天~今天：尚无任何已结束 bar，仅提供昨天完整 48 根即通过。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(common, "cn_now", lambda: real_datetime(2026, 12, 8, 8, 40, 0, tzinfo=cn_tz), raising=False)

    def _fail(*a, **kw):
        raise ConnectionError("down")

    # 仅提供昨天 2026-12-07 完整 48 根
    yest_df = _make_5m_day_bars("2026-12-07").rename(columns={"datetime": "day"})
    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: yest_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _fail)

    out_path = tmp_path / "premarket_0840.csv"
    _, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-08",
        file_path=str(out_path), period="min", freq="5",
    )
    assert "Rows: 48" in summary
    assert len(pd.read_csv(out_path)) == 48


def test_query_stock_a_min_suspended_days_evidence(monkeypatch, tmp_path):
    """独立停牌证据对照：3 天缺中间 1 天，不传 suspended_days 拒绝并报错，传入则豁免通过。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.common import CoverageError
    from local_datasource.providers.router import get_router

    halt_df = pd.concat([_make_5m_day_bars("2026-12-07"), _make_5m_day_bars("2026-12-09")], ignore_index=True)

    def _fail(*a, **kw):
        raise ConnectionError("down")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: halt_df.rename(columns={"datetime": "day"}))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _fail)

    get_router().reset()
    no_ev_path = tmp_path / "no_suspended_ev.csv"
    with pytest.raises(CoverageError, match="补数"):
        query_stock(
            "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
            file_path=str(no_ev_path), period="min", freq="5",
        )
    assert not no_ev_path.exists()

    get_router().reset()
    with_ev_path = tmp_path / "with_suspended_ev.csv"
    _, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(with_ev_path), period="min", freq="5",
        suspended_days={"2026-12-08"},
    )
    assert "Rows: 96" in summary
    assert len(pd.read_csv(with_ev_path)) == 96


def test_query_stock_a_min_conflicting_slot_switches_and_no_backup_does_not_write(monkeypatch, tmp_path):
    """48 根 + 1 根同槽冲突(09:35 close=999)：有备源时切源至 Baostock 并只写 48 行；无备源时报错且不落盘（含 MCP server.query_stock）。"""
    from local_datasource import server
    from local_datasource.providers import common, stock
    from local_datasource.providers.common import SchemaDriftError
    from local_datasource.providers.router import get_router

    day = "2026-12-07"
    clean_48 = _make_5m_day_bars(day, base_price=100.0)
    clean_48.loc[0, "close"] = 100.0
    conflict_row = clean_48.iloc[[0]].copy()
    conflict_row["close"] = 999.0
    conflict_49 = pd.concat([clean_48, conflict_row], ignore_index=True)

    def _fail(*a, **kw):
        raise ConnectionError("down")

    # 1) 有备源：新浪返回冲突 49 行 → 切源 1 次至 Baostock，CSV 恰好 48 行且 09:35 close=100.0
    bs_calls = []

    def _bs_clean(*a, **kw):
        bs_calls.append(1)
        return clean_48.copy()

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: conflict_49.rename(columns={"datetime": "day"}))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _bs_clean)

    get_router().reset()
    out_path = tmp_path / "conflict_fallback.csv"
    _, summary = query_stock(
        "600519", market="a", start_date=day, end_date=day,
        file_path=str(out_path), period="min", freq="5",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in summary
    assert "Rows: 48" in summary
    written = pd.read_csv(out_path)
    assert len(written) == 48
    assert written["datetime"].is_unique
    assert written.loc[written["datetime"] == f"{day} 09:35:00", "close"].iloc[0] == 100.0

    # 2) 经 MCP server.query_stock 入口验证冲突切源与返回摘要
    get_router().reset()
    mcp_path = tmp_path / "conflict_mcp.csv"
    mcp_summary = server.query_stock(
        ticker="600519", market="a", start_date=day, end_date=day,
        file_path=str(mcp_path), period="min", freq="5",
    )
    assert len(bs_calls) == 2
    assert "Source: baostock (fallback)" in mcp_summary
    assert "Rows: 48" in mcp_summary
    mcp_written = pd.read_csv(mcp_path)
    assert len(mcp_written) == 48
    assert mcp_written.loc[mcp_written["datetime"] == f"{day} 09:35:00", "close"].iloc[0] == 100.0

    # 3) 无可用备源时：query_stock 抛异常且 CSV 不落盘；server.query_stock 返回 Error calling query_stock: 且 CSV 不落盘
    monkeypatch.setattr(stock, "fetch_baostock_min", _fail)

    get_router().reset()
    no_backup_path = tmp_path / "conflict_no_backup.csv"
    with pytest.raises(ValueError, match="同时间槽价格冲突"):
        query_stock(
            "600519", market="a", start_date=day, end_date=day,
            file_path=str(no_backup_path), period="min", freq="5",
        )
    assert not no_backup_path.exists()

    get_router().reset()
    no_backup_mcp_path = tmp_path / "conflict_no_backup_mcp.csv"
    err_msg = server.query_stock(
        ticker="600519", market="a", start_date=day, end_date=day,
        file_path=str(no_backup_mcp_path), period="min", freq="5",
    )
    assert err_msg.startswith("Error calling query_stock:")
    assert not no_backup_mcp_path.exists()


def test_query_stock_a_min_exact_duplicate_slot_dedups_without_switching(monkeypatch, tmp_path):
    """48 根 + 1 根完全相同的重复 09:35 → 不切源(Baostock 调用 0 次)、CSV 恰好 48 行。"""
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    day = "2026-12-07"
    clean_48 = _make_5m_day_bars(day, base_price=100.0)
    dup_49 = pd.concat([clean_48, clean_48.iloc[[0]]], ignore_index=True)
    assert len(dup_49) == 49

    bs_calls = []

    def _fail(*a, **kw):
        raise ConnectionError("down")

    def _bs_track(*a, **kw):
        bs_calls.append(1)
        return clean_48.copy()

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: dup_49.rename(columns={"datetime": "day"}))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _bs_track)

    get_router().reset()
    out_path = tmp_path / "exact_dup.csv"
    _, summary = query_stock(
        "600519", market="a", start_date=day, end_date=day,
        file_path=str(out_path), period="min", freq="5",
    )
    assert len(bs_calls) == 0
    assert "Source: sina" in summary
    assert "Rows: 48" in summary
    written = pd.read_csv(out_path)
    assert len(written) == 48
    assert written["datetime"].is_unique


def test_query_stock_tencent_effective_window_multi_and_single_segment(monkeypatch, tmp_path):
    """688256 (listing_date=2020-07-20) 跨两年与单段双场景：请求起点严格为 2020-07-20 且 CSV 不含 2020-07-17。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(
        sources,
        "cn_now",
        lambda: real_datetime(2026, 12, 17, 15, 30, 0, tzinfo=cn_tz),
        raising=False,
    )

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    # 1) 跨两年窗口 2018-01-01 ~ 2022-12-31
    calls_multi: list[str] = []

    def fake_get_multi(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        calls_multi.append(param)
        seg_start = param.split(",")[2]
        if seg_start == "2020-07-20":
            rows = [
                ["2020-07-17", "999.0", "999.0", "999.0", "999.0", "9999"],
                ["2020-07-20", "100.0", "101.0", "102.0", "99.0", "1000"],
                ["2020-07-21", "101.0", "102.0", "103.0", "100.0", "1000"],
            ]
        elif seg_start == "2022-01-01":
            rows = [["2022-01-04", "102.0", "103.0", "104.0", "101.0", "1000"]]
        else:
            rows = []
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh688256": {"qfqday": rows}}},
        })()

    get_router().reset()
    monkeypatch.setattr(sources.requests, "get", fake_get_multi)
    multi_path = tmp_path / "688256_multi.csv"
    _, summary_multi = query_stock(
        "688256", market="a", start_date="2018-01-01", end_date="2022-12-31",
        file_path=str(multi_path), adjust="qfq", listing_date="2020-07-20",
    )
    assert "Source: tencent" in summary_multi
    assert len(calls_multi) == 2
    assert calls_multi[0].split(",")[2] == "2020-07-20"
    assert not any("2018-" in c or "2019-" in c for c in calls_multi)
    df_multi = pd.read_csv(multi_path)
    assert "2020-07-17" not in df_multi["date"].tolist()
    assert df_multi["date"].tolist() == ["2020-07-20", "2020-07-21", "2022-01-04"]
    assert df_multi["close"].tolist() == [101.0, 102.0, 103.0]

    # 2) 单段窗口 2020-07-17 ~ 2020-07-21
    calls_single: list[str] = []

    def fake_get_single(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        calls_single.append(param)
        rows = [
            ["2020-07-17", "999.0", "999.0", "999.0", "999.0", "9999"],
            ["2020-07-20", "100.0", "101.0", "102.0", "99.0", "1000"],
            ["2020-07-21", "101.0", "102.0", "103.0", "100.0", "1000"],
        ]
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh688256": {"qfqday": rows}}},
        })()

    get_router().reset()
    monkeypatch.setattr(sources.requests, "get", fake_get_single)
    single_path = tmp_path / "688256_single.csv"
    _, summary_single = query_stock(
        "688256", market="a", start_date="2020-07-17", end_date="2020-07-21",
        file_path=str(single_path), adjust="qfq", listing_date="2020-07-20",
    )
    assert "Source: tencent" in summary_single
    assert len(calls_single) == 1
    assert calls_single[0].split(",")[2] == "2020-07-20"
    df_single = pd.read_csv(single_path)
    assert "2020-07-17" not in df_single["date"].tolist()
    assert df_single["date"].tolist() == ["2020-07-20", "2020-07-21"]
    assert df_single["close"].tolist() == [101.0, 102.0]


def test_query_stock_pre_ipo_window_zero_tencent_requests_and_switches_source(monkeypatch, tmp_path):
    """完全上市前窗口 2018-01-01~2019-12-31 (listing_date=2020-07-20)：腾讯请求次数严格为 0；已上市有效范围空仍切源。"""
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    tx_calls: list[str] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        tx_calls.append((params or {}).get("param", ""))
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh688256": {"qfqday": []}}},
        })()

    monkeypatch.setattr(sources.requests, "get", fake_get)

    # 1) 完全上市前窗口 -> 腾讯请求次数严格为 0
    get_router().reset()
    pre_path = tmp_path / "pre_ipo_zero.csv"
    with pytest.raises(Exception):
        query_stock(
            "688256", market="a", start_date="2018-01-01", end_date="2019-12-31",
            file_path=str(pre_path), adjust="qfq", listing_date="2020-07-20",
        )
    assert tx_calls == []
    assert not pre_path.exists()

    # 2) 已上市但本页有效范围无数据 -> 切源到 baostock
    get_router().reset()
    bs_df = pd.DataFrame({
        "date": ["2020-07-20", "2020-07-21"],
        "open": [100.0, 101.0], "high": [102.0, 103.0],
        "low": [99.0, 100.0], "close": [101.0, 102.0], "volume": [1000.0, 1000.0],
    })
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_df.copy())
    post_path = tmp_path / "post_ipo_empty_switch.csv"
    _, summary = query_stock(
        "688256", market="a", start_date="2020-07-20", end_date="2020-07-21",
        file_path=str(post_path), adjust="qfq", listing_date="2020-07-20",
    )
    assert len(tx_calls) == 1
    assert "Source: baostock (fallback)" in summary
    assert len(pd.read_csv(post_path)) == 2


def test_server_query_stock_trusted_listing_date_evidence_vs_no_evidence(monkeypatch, tmp_path):
    """真实 MCP server.query_stock 对照：有可信上市日证据(688256)跳过 2018-19 命中腾讯并剔除 07-17；无证据(688999)拒绝空页切源或报错不落盘。"""
    from local_datasource import server
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    # 1) 有证据：688256 命中本地可信上市日 2020-07-20
    calls_688256: list[str] = []

    def fake_get_688256(url, params=None, headers=None, timeout=None):
        param = (params or {}).get("param", "")
        calls_688256.append(param)
        seg_start = param.split(",")[2]
        if seg_start == "2020-07-20":
            rows = [
                ["2020-07-17", "999.0", "999.0", "999.0", "999.0", "9999"],
                ["2020-07-20", "100.0", "101.0", "102.0", "99.0", "1000"],
                ["2020-07-21", "101.0", "102.0", "103.0", "100.0", "1000"],
            ]
        elif seg_start == "2022-01-01":
            rows = [["2022-01-04", "102.0", "103.0", "104.0", "101.0", "1000"]]
        else:
            rows = []
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh688256": {"qfqday": rows}}},
        })()

    get_router().reset()
    monkeypatch.setattr(sources.requests, "get", fake_get_688256)
    out_688256 = tmp_path / "mcp_688256.csv"
    summary_688256 = server.query_stock(
        ticker="688256", market="a", start_date="2018-01-01", end_date="2022-12-31",
        file_path=str(out_688256), adjust="qfq",
    )
    assert "Source: tencent" in summary_688256
    assert len(calls_688256) == 2
    assert calls_688256[0].split(",")[2] == "2020-07-20"
    df_688256 = pd.read_csv(out_688256)
    assert "2020-07-17" not in df_688256["date"].tolist()
    assert df_688256["date"].tolist() == ["2020-07-20", "2020-07-21", "2022-01-04"]

    # 2) 无证据：688999 未收录于可信元数据 -> 2018-19 空页拒绝腾讯并切源至 baostock
    def fake_get_688999(url, params=None, headers=None, timeout=None):
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh688999": {"qfqday": []}}},
        })()

    bs_df = pd.DataFrame({
        "date": ["2020-07-20", "2022-01-04"],
        "open": [50.0, 52.0], "high": [51.0, 53.0],
        "low": [49.0, 51.0], "close": [50.5, 52.5], "volume": [1000.0, 1000.0],
    })
    get_router().reset()
    monkeypatch.setattr(sources.requests, "get", fake_get_688999)
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_df.copy())
    out_688999_ok = tmp_path / "mcp_688999_ok.csv"
    summary_688999_ok = server.query_stock(
        ticker="688999", market="a", start_date="2018-01-01", end_date="2022-12-31",
        file_path=str(out_688999_ok), adjust="qfq",
    )
    assert "Source: baostock (fallback)" in summary_688999_ok
    assert len(pd.read_csv(out_688999_ok)) == 2

    # 3) 无证据且全源失败 -> 返回 Error calling query_stock: 且 CSV 不落盘
    get_router().reset()
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)
    out_688999_fail = tmp_path / "mcp_688999_fail.csv"
    err_msg = server.query_stock(
        ticker="688999", market="a", start_date="2018-01-01", end_date="2022-12-31",
        file_path=str(out_688999_fail), adjust="qfq",
    )
    assert err_msg.startswith("Error calling query_stock:")
    assert not out_688999_fail.exists()


def test_query_stock_a_min_premarket_0840_strips_future_today_1500_bar(monkeypatch, tmp_path):
    """北京时间次日 08:40，上游给昨天 48 根 + 今天 15:00(共 49 根) → 剔除未来 15:00，CSV 恰好只写昨天 48 行且不切源。"""
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(common, "cn_now", lambda: real_datetime(2026, 12, 8, 8, 40, 0, tzinfo=cn_tz), raising=False)

    yest_48 = _make_5m_day_bars("2026-12-07", base_price=100.0)
    future_row = yest_48.iloc[[-1]].copy()
    future_row["datetime"] = "2026-12-08 15:00:00"
    dirty_49 = pd.concat([yest_48, future_row], ignore_index=True)

    backup_calls = []

    def _backup_fail(*a, **kw):
        backup_calls.append(1)
        raise ConnectionError("down")

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: dirty_49.rename(columns={"datetime": "day"}))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _backup_fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _backup_fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _backup_fail)

    out_path = tmp_path / "premarket_strip_future.csv"
    _, summary = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-08",
        file_path=str(out_path), period="min", freq="5",
    )
    assert len(backup_calls) == 0
    assert "Rows: 48" in summary
    written = pd.read_csv(out_path)
    assert len(written) == 48
    assert all(dt.startswith("2026-12-07") for dt in written["datetime"])


@pytest.mark.parametrize("bad_close", ["--", None, float("nan"), float("inf"), float("-inf")])
def test_mcp_query_stock_a_min_invalid_close_switches_and_no_backup_does_not_write(monkeypatch, tmp_path, bad_close):
    """MCP server.query_stock: 09:35 close 为非数值/NaN/inf 时整源拒绝并切源至 Baostock；无备源时返回 Error 且不落盘。"""
    from local_datasource import server
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    day = "2026-12-07"
    clean_48 = _make_5m_day_bars(day, base_price=100.0)
    clean_48.loc[0, "close"] = 100.0

    bad_48 = clean_48.copy()
    bad_48["close"] = bad_48["close"].astype(object)
    bad_48.loc[0, "close"] = bad_close

    def _fail(*a, **kw):
        raise ConnectionError("down")

    bs_calls = []

    def _bs_clean(*a, **kw):
        bs_calls.append(1)
        return clean_48.copy()

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: bad_48.rename(columns={"datetime": "day"}))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _bs_clean)

    # 1) 有有效备源：Baostock 恰好调用 1 次，CSV 共 48 行且 09:35 close == 100.0
    get_router().reset()
    mcp_path = tmp_path / "bad_close_fallback.csv"
    mcp_summary = server.query_stock(
        ticker="600519", market="a", start_date=day, end_date=day,
        file_path=str(mcp_path), period="min", freq="5",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in mcp_summary
    assert "Rows: 48" in mcp_summary
    written = pd.read_csv(mcp_path)
    assert len(written) == 48
    assert written.loc[written["datetime"] == f"{day} 09:35:00", "close"].iloc[0] == 100.0

    # 2) 无有效备源：MCP 返回 Error calling query_stock: 且不创建 CSV
    monkeypatch.setattr(stock, "fetch_baostock_min", _fail)
    get_router().reset()
    no_backup_path = tmp_path / "bad_close_no_backup.csv"
    err_msg = server.query_stock(
        ticker="600519", market="a", start_date=day, end_date=day,
        file_path=str(no_backup_path), period="min", freq="5",
    )
    assert err_msg.startswith("Error calling query_stock:")
    assert not no_backup_path.exists()


def test_mcp_query_stock_a_min_allows_zero_volume_and_missing_amount(monkeypatch, tmp_path):
    """MCP server.query_stock: volume=0 且不含 amount 列时合法放行，不切源正常写出 48 行。"""
    from local_datasource import server
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    day = "2026-12-07"
    zero_vol_48 = _make_5m_day_bars(day, base_price=100.0)
    zero_vol_48["volume"] = 0.0
    assert "amount" not in zero_vol_48.columns

    bs_calls = []

    def _fail(*a, **kw):
        raise ConnectionError("down")

    def _bs_track(*a, **kw):
        bs_calls.append(1)
        return zero_vol_48.copy()

    monkeypatch.setattr(common.ak, "stock_zh_a_hist_min_sina", lambda *a, **kw: zero_vol_48.rename(columns={"datetime": "day"}))
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_min_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_min", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_min", _bs_track)

    get_router().reset()
    out_path = tmp_path / "zero_vol_no_amount.csv"
    mcp_summary = server.query_stock(
        ticker="600519", market="a", start_date=day, end_date=day,
        file_path=str(out_path), period="min", freq="5",
    )
    assert len(bs_calls) == 0
    assert "Source: sina" in mcp_summary
    assert "Rows: 48" in mcp_summary
    written = pd.read_csv(out_path)
    assert len(written) == 48
    assert (written["volume"] == 0.0).all()


def test_query_stock_a_daily_tencent_missing_middle_day_fallback_and_both_fail_no_csv(monkeypatch, tmp_path):
    """单页中间缺日(600519, 2026-12-07~2026-12-09 缺 8 日)：腾讯抛 CoverageError 切源至完整 Baostock(3 行)；备源也缺 8 日则 MCP 报错且不落盘。"""
    from local_datasource import server
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    payload_missing_mid = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-12-07", "1500.0", "1510.0", "1520.0", "1490.0", "100"],
                    ["2026-12-09", "1520.0", "1530.0", "1540.0", "1510.0", "120"],
                ]
            }
        },
    }
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: payload_missing_mid,
        })(),
    )

    bs_calls: list[int] = []
    bs_full_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [1500.0, 1510.0, 1520.0],
        "high": [1520.0, 1525.0, 1540.0],
        "low": [1490.0, 1505.0, 1510.0],
        "close": [1510.0, 1520.0, 1530.0],
        "volume": [10000.0, 11000.0, 12000.0],
    })

    def _bs_full(*a, **kw):
        bs_calls.append(1)
        return bs_full_df.copy()

    monkeypatch.setattr(stock, "fetch_baostock_daily", _bs_full)

    # 1) 腾讯缺 12-08 → 切源至完整 Baostock (调用 1 次)，MCP 返回成功且 CSV 写出 3 行
    get_router().reset()
    ok_path = tmp_path / "daily_missing_mid_fallback.csv"
    summary_ok = server.query_stock(
        ticker="600519",
        market="a",
        start_date="2026-12-07",
        end_date="2026-12-09",
        file_path=str(ok_path),
        adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in summary_ok
    assert "Rows: 3" in summary_ok
    df_ok = pd.read_csv(ok_path)
    assert df_ok["date"].tolist() == ["2026-12-07", "2026-12-08", "2026-12-09"]
    assert df_ok["close"].tolist() == [1510.0, 1520.0, 1530.0]

    # 2) 备源也缺 12-08 → 备源同样抛 CoverageError，MCP 返回 Error calling query_stock: 且不创建 CSV
    bs_gap_df = bs_full_df.iloc[[0, 2]].copy()
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_gap_df.copy())
    get_router().reset()
    fail_path = tmp_path / "daily_missing_mid_both_fail.csv"
    err_msg = server.query_stock(
        ticker="600519",
        market="a",
        start_date="2026-12-07",
        end_date="2026-12-09",
        file_path=str(fail_path),
        adjust="qfq",
    )
    assert err_msg.startswith("Error calling query_stock:")
    assert not fail_path.exists()


def test_query_stock_a_daily_tencent_multipage_missing_one_day_switches_to_backup(monkeypatch, tmp_path):
    """跨页非空但某页少一天(2024-01-02~2026-01-07)：2026 页有 05/07 缺 06 → 抛 CoverageError(首个缺失 2026-01-06, 总数 1) 并切源到完整备源。"""
    from local_datasource import server
    from local_datasource.providers import common, sources, stock
    from local_datasource.providers.common import CoverageError
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    verified_2025_days = [
        d.strftime("%Y-%m-%d")
        for d in pd.date_range("2025-01-01", "2025-12-31", freq="D")
        if common.is_cn_trading_day(d)
    ]
    rows_2024_2025 = [["2024-01-02", "100.0", "101.0", "102.0", "99.0", "100"]] + [
        [day, "100.0", "101.0", "102.0", "99.0", "100"] for day in verified_2025_days
    ]
    # 2026 页非空，但少了 2026-01-06
    rows_2026_missing_06 = [
        ["2026-01-05", "110.0", "111.0", "112.0", "109.0", "100"],
        ["2026-01-07", "112.0", "113.0", "114.0", "111.0", "100"],
    ]

    def fake_get(url, params=None, headers=None, timeout=None):
        seg_start = (params or {}).get("param", "").split(",")[2]
        rows = rows_2024_2025 if seg_start == "2024-01-02" else rows_2026_missing_06
        return type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh600519": {"qfqday": rows}}},
        })()

    monkeypatch.setattr(sources.requests, "get", fake_get)

    # 先直接验证 fetch_tencent_http_daily 抛出含首个缺失 2026-01-06 与总数 1 的 CoverageError
    with pytest.raises(CoverageError, match=r"缺失 1 个已收盘交易日.*首个缺失: 2026-01-06"):
        sources.fetch_tencent_http_daily("sh600519", "2024-01-02", "2026-01-07", adjust="qfq")

    # 再验证走 MCP server.query_stock 切源至完整 Baostock
    all_days = ["2024-01-02"] + verified_2025_days + ["2026-01-05", "2026-01-06", "2026-01-07"]
    bs_full_df = pd.DataFrame({
        "date": all_days,
        "open": [100.0] * len(all_days),
        "high": [102.0] * len(all_days),
        "low": [99.0] * len(all_days),
        "close": [101.0] * len(all_days),
        "volume": [10000.0] * len(all_days),
    })
    bs_calls: list[int] = []
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or bs_full_df.copy())

    get_router().reset()
    out_path = tmp_path / "daily_multipage_missing_one.csv"
    summary = server.query_stock(
        ticker="600519",
        market="a",
        start_date="2024-01-02",
        end_date="2026-01-07",
        file_path=str(out_path),
        adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in summary
    df_out = pd.read_csv(out_path)
    assert "2026-01-06" in df_out["date"].tolist()
    assert len(df_out) == len(all_days)


def test_query_stock_a_daily_tencent_first_last_missing_vs_complete_page(monkeypatch, tmp_path):
    """首日缺(缺 12-07)、尾日缺(缺 12-09)均拦截切源；完整页(7/8/9 日全齐)不切源(备源调用 0 次)。"""
    from local_datasource import server
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    bs_full_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [10.0, 11.0, 12.0],
        "high": [10.5, 11.5, 12.5],
        "low": [9.5, 10.5, 11.5],
        "close": [10.2, 11.2, 12.2],
        "volume": [1000.0, 1000.0, 1000.0],
    })
    bs_calls: list[int] = []
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or bs_full_df.copy())

    all_tx_rows = [
        ["2026-12-07", "10.0", "10.2", "10.5", "9.5", "10"],
        ["2026-12-08", "11.0", "11.2", "11.5", "10.5", "10"],
        ["2026-12-09", "12.0", "12.2", "12.5", "11.5", "10"],
    ]

    # 1) 首日缺 (缺 12-07)
    get_router().reset()
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh600519": {"qfqday": all_tx_rows[1:]}}},
        })(),
    )
    s1 = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(tmp_path / "missing_first.csv"), adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in s1

    # 2) 尾日缺 (缺 12-09)
    get_router().reset()
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh600519": {"qfqday": all_tx_rows[:2]}}},
        })(),
    )
    s2 = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(tmp_path / "missing_last.csv"), adjust="qfq",
    )
    assert len(bs_calls) == 2
    assert "Source: baostock (fallback)" in s2

    # 3) 完整页 (7/8/9 全齐) -> 不切源 (Baostock 仍为 2 次，本次 0 次)
    get_router().reset()
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh600519": {"qfqday": all_tx_rows}}},
        })(),
    )
    ok_path = tmp_path / "complete_page.csv"
    s3 = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(ok_path), adjust="qfq",
    )
    assert len(bs_calls) == 2
    assert "Source: tencent" in s3
    assert len(pd.read_csv(ok_path)) == 3


def test_query_stock_a_daily_holiday_and_suspended_days_no_false_positive(monkeypatch, tmp_path):
    """休市与停牌独立证据不误报：国庆 10-01~10-08 仅 10-08 通过；缺 12-08 但传 suspended_days={'2026-12-08'} 通过且不切源。"""
    from local_datasource import server
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    bs_calls: list[int] = []
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or pd.DataFrame())

    # 1) 国庆休市 2026-10-01 ~ 2026-10-08 仅返回 2026-10-08 -> 正常通过不切源
    get_router().reset()
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {
                "code": 0,
                "data": {"sh600519": {"qfqday": [["2026-10-08", "1500.0", "1510.0", "1520.0", "1490.0", "100"]]}},
            },
        })(),
    )
    oct_path = tmp_path / "oct_holiday_ok.csv"
    s_oct = server.query_stock(
        ticker="600519", market="a", start_date="2026-10-01", end_date="2026-10-08",
        file_path=str(oct_path), adjust="qfq",
    )
    assert len(bs_calls) == 0
    assert "Source: tencent" in s_oct
    assert pd.read_csv(oct_path)["date"].tolist() == ["2026-10-08"]

    # 2) 2026-12-07 ~ 2026-12-09 缺 8 日但传入独立证据 suspended_days={'2026-12-08'} -> 正常通过不切源
    get_router().reset()
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {
                "code": 0,
                "data": {
                    "sh600519": {
                        "qfqday": [
                            ["2026-12-07", "1500.0", "1510.0", "1520.0", "1490.0", "100"],
                            ["2026-12-09", "1520.0", "1530.0", "1540.0", "1510.0", "120"],
                        ]
                    }
                },
            },
        })(),
    )
    susp_path = tmp_path / "suspended_day_ok.csv"
    _, s_susp = query_stock(
        "600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(susp_path), adjust="qfq", suspended_days={"2026-12-08"},
    )
    assert len(bs_calls) == 0
    assert "Source: tencent" in s_susp
    assert pd.read_csv(susp_path)["date"].tolist() == ["2026-12-07", "2026-12-09"]


def test_p1_mcp_688827_default_deployment_strips_pre_ipo_dirty_row(monkeypatch, tmp_path):
    """① 688827（钶锐锶，上市日 2026-11-10）默认部署：新浪返回 11-09 脏行 + 11-10/11/12 → CSV 严格写 3 行，绝不含 11-09。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    monkeypatch.delenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", raising=False)
    monkeypatch.delenv("LOCAL_DATASOURCE_LISTING_DATES_FILE", raising=False)
    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    sina_df = pd.DataFrame({
        "date": ["2026-11-09", "2026-11-10", "2026-11-11", "2026-11-12"],
        "open": [999.0, 50.0, 51.0, 52.0],
        "high": [999.0, 52.0, 53.0, 54.0],
        "low": [999.0, 49.0, 50.0, 51.0],
        "close": [999.0, 51.0, 52.0, 53.0],
        "volume": [9999.0, 1000.0, 1100.0, 1200.0],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: sina_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    out_path = tmp_path / "688827_default.csv"
    summary = server.query_stock(
        ticker="688827",
        market="a",
        start_date="2026-11-09",
        end_date="2026-11-12",
        file_path=str(out_path),
        adjust="qfq",
    )
    assert "Rows: 3" in summary
    df = pd.read_csv(out_path)
    assert df["date"].tolist() == ["2026-11-10", "2026-11-11", "2026-11-12"]
    assert "2026-11-09" not in df["date"].tolist()


def test_p1_mcp_000016_default_deployment_suspension_passes(monkeypatch, tmp_path):
    """② 000016（深康佳 A，2026-08-24~2026-08-27 停牌）默认部署：新浪仅返 08-21 与 08-28 → 成功写 2 行，不补造停牌日。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    monkeypatch.delenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", raising=False)
    monkeypatch.delenv("LOCAL_DATASOURCE_LISTING_DATES_FILE", raising=False)
    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    sina_df = pd.DataFrame({
        "date": ["2026-08-21", "2026-08-28"],
        "open": [4.0, 4.4],
        "high": [4.1, 4.5],
        "low": [3.9, 4.2],
        "close": [4.05, 4.45],
        "volume": [10000.0, 20000.0],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: sina_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    out_path = tmp_path / "000016_default.csv"
    summary = server.query_stock(
        ticker="000016",
        market="a",
        start_date="2026-08-21",
        end_date="2026-08-28",
        file_path=str(out_path),
        adjust="qfq",
    )
    assert "Rows: 2" in summary
    df = pd.read_csv(out_path)
    assert df["date"].tolist() == ["2026-08-21", "2026-08-28"]


def test_p1_mcp_no_evidence_control_rejects_unverified_and_no_csv(monkeypatch, tmp_path):
    """③ 拿掉证据对照：空映射 YAML 下查 688827（仅给 11-10/11/12）与 000016（仅给 08-21/28）→ 均含'未核实个券'且无 CSV。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    empty_status = tmp_path / "empty_status.yaml"
    empty_status.write_text("a: {}\n", encoding="utf-8")
    monkeypatch.setenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", str(empty_status))

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    # 688827 无证据时缺 11-09
    get_router().reset()
    sina_688827 = pd.DataFrame({
        "date": ["2026-11-10", "2026-11-11", "2026-11-12"],
        "open": [50.0, 51.0, 52.0],
        "high": [52.0, 53.0, 54.0],
        "low": [49.0, 50.0, 51.0],
        "close": [51.0, 52.0, 53.0],
        "volume": [1000.0, 1100.0, 1200.0],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: sina_688827.copy())
    out_688827 = tmp_path / "no_ev_688827.csv"
    err_688827 = server.query_stock(
        ticker="688827", market="a", start_date="2026-11-09", end_date="2026-11-12",
        file_path=str(out_688827), adjust="qfq",
    )
    assert "个券交易状态未核实" in err_688827
    assert not out_688827.exists()

    # 000016 无证据时缺 08-24~08-27
    get_router().reset()
    sina_000016 = pd.DataFrame({
        "date": ["2026-08-21", "2026-08-28"],
        "open": [4.0, 4.4],
        "high": [4.1, 4.5],
        "low": [3.9, 4.2],
        "close": [4.05, 4.45],
        "volume": [10000.0, 20000.0],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: sina_000016.copy())
    out_000016 = tmp_path / "no_ev_000016.csv"
    err_000016 = server.query_stock(
        ticker="000016", market="a", start_date="2026-08-21", end_date="2026-08-28",
        file_path=str(out_000016), adjust="qfq",
    )
    assert "个券交易状态未核实" in err_000016
    assert not out_000016.exists()


def test_p1_mcp_600519_verified_confirmed_gap_switches_and_both_fail(monkeypatch, tmp_path):
    """④ 普通已核实股票 600519 三天真缺中日：备源完整时切源 1 次写 3 行；备源也缺则报'已确认应有交易但缺失'且无 CSV。"""
    from local_datasource import server
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    verified_status = tmp_path / "verified_600519.yaml"
    verified_status.write_text(
        'a:\n'
        '  sh600519:\n'
        '    name: 贵州茅台\n'
        '    listing_date: "2001-08-27"\n'
        '    source: "SSE 600519 交易日证据"\n'
        '    suspensions: []\n'
        '    verified_trading_ranges:\n'
        '      - start: "2026-12-07"\n'
        '        end: "2026-12-09"\n'
        '        source: "SSE 2026-12 交易状态"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", str(verified_status))

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    payload_missing_mid = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-12-07", "1500.0", "1510.0", "1520.0", "1490.0", "100"],
                    ["2026-12-09", "1520.0", "1530.0", "1540.0", "1510.0", "120"],
                ]
            }
        },
    }
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: payload_missing_mid,
        })(),
    )

    bs_calls: list[int] = []
    bs_full_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [1500.0, 1510.0, 1520.0],
        "high": [1520.0, 1525.0, 1540.0],
        "low": [1490.0, 1505.0, 1510.0],
        "close": [1510.0, 1520.0, 1530.0],
        "volume": [10000.0, 11000.0, 12000.0],
    })
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or bs_full_df.copy())

    get_router().reset()
    ok_path = tmp_path / "600519_ok.csv"
    s_ok = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(ok_path), adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Rows: 3" in s_ok
    assert len(pd.read_csv(ok_path)) == 3

    # 备源也缺 8 日
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_full_df.iloc[[0, 2]].copy())
    get_router().reset()
    fail_path = tmp_path / "600519_fail.csv"
    err = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(fail_path), adjust="qfq",
    )
    assert "已确认应有交易但缺失" in err
    assert not fail_path.exists()


def test_p1_mcp_000001_suspension_isolation_rejects(monkeypatch, tmp_path):
    """⑤ 停牌隔离对照：默认部署查 000001 在 2026-08-21~2026-08-28 仅返 08-21 与 08-28 → 拒绝落盘，不串用 000016 停牌豁免。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    monkeypatch.delenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", raising=False)
    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    sina_000001 = pd.DataFrame({
        "date": ["2026-08-21", "2026-08-28"],
        "open": [10.0, 10.5],
        "high": [10.2, 10.6],
        "low": [9.9, 10.3],
        "close": [10.1, 10.4],
        "volume": [10000.0, 12000.0],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: sina_000001.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    out_path = tmp_path / "000001_isolated.csv"
    err = server.query_stock(
        ticker="000001", market="a", start_date="2026-08-21", end_date="2026-08-28",
        file_path=str(out_path), adjust="qfq",
    )
    assert err.startswith("Error calling query_stock:")
    assert not out_path.exists()


def test_p1_mcp_registry_loaded_once_per_request_across_failovers(monkeypatch, tmp_path):
    """⑥ 按请求一次解析复用：一次 server.query_stock 经历新浪→东财→腾讯→Baostock 多次切源，元数据加载仅执行 1 次。"""
    from local_datasource import server
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    monkeypatch.delenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", raising=False)
    get_router().reset()

    load_calls: list[int] = []
    orig_loader = stock.load_security_status_registry

    def _spy_loader():
        load_calls.append(1)
        return orig_loader()

    monkeypatch.setattr(stock, "load_security_status_registry", _spy_loader)

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: {"code": 0, "data": {"sh600519": {"qfqday": []}}},
        })(),
    )
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    bs_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [1500.0, 1510.0, 1520.0],
        "high": [1520.0, 1525.0, 1540.0],
        "low": [1490.0, 1505.0, 1510.0],
        "close": [1510.0, 1520.0, 1530.0],
        "volume": [10000.0, 11000.0, 12000.0],
    })
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_df.copy())

    out_path = tmp_path / "once_per_req.csv"
    summary = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), adjust="qfq",
    )
    assert "Source: baostock (fallback)" in summary
    assert len(load_calls) == 1


def test_p1_mcp_000016_strips_full_day_halt_dirty_bar_sina_tencent_baostock(monkeypatch, tmp_path):
    """P1: 000016 (2026-08-24~2026-08-27 停牌) 混入 08-24 (close=999) 脏行时，新浪/腾讯/Baostock 三路径均只写 2 行且不含 08-24 与 999。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    monkeypatch.delenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", raising=False)
    monkeypatch.delenv("LOCAL_DATASOURCE_LISTING_DATES_FILE", raising=False)

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    dirty_df = pd.DataFrame({
        "date": ["2026-08-21", "2026-08-24", "2026-08-28"],
        "open": [4.0, 999.0, 4.4],
        "high": [4.1, 999.0, 4.5],
        "low": [3.9, 999.0, 4.2],
        "close": [4.05, 999.0, 4.45],
        "volume": [10000.0, 0.0, 20000.0],
    })

    # 1) 主源新浪路径
    get_router().reset()
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: dirty_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    sina_csv = tmp_path / "000016_sina_dirty.csv"
    s_sina = server.query_stock(
        ticker="000016", market="a", start_date="2026-08-21", end_date="2026-08-28",
        file_path=str(sina_csv), adjust="qfq",
    )
    assert "Rows: 2" in s_sina
    assert "Source: sina" in s_sina
    df_sina = pd.read_csv(sina_csv)
    assert df_sina["date"].tolist() == ["2026-08-21", "2026-08-28"]
    assert "2026-08-24" not in df_sina["date"].tolist()
    assert 999.0 not in df_sina["close"].tolist()

    # 2) 备源腾讯路径（新浪/东财失败）
    get_router().reset()
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: dirty_df.copy())

    tencent_csv = tmp_path / "000016_tencent_dirty.csv"
    s_tencent = server.query_stock(
        ticker="000016", market="a", start_date="2026-08-21", end_date="2026-08-28",
        file_path=str(tencent_csv), adjust="qfq",
    )
    assert "Rows: 2" in s_tencent
    assert "Source: tencent" in s_tencent
    df_tencent = pd.read_csv(tencent_csv)
    assert df_tencent["date"].tolist() == ["2026-08-21", "2026-08-28"]
    assert "2026-08-24" not in df_tencent["date"].tolist()
    assert 999.0 not in df_tencent["close"].tolist()

    # 3) 备源 Baostock 路径（前面全失败）
    get_router().reset()
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: dirty_df.copy())

    bs_csv = tmp_path / "000016_baostock_dirty.csv"
    s_bs = server.query_stock(
        ticker="000016", market="a", start_date="2026-08-21", end_date="2026-08-28",
        file_path=str(bs_csv), adjust="qfq",
    )
    assert "Rows: 2" in s_bs
    assert "Source: baostock (fallback)" in s_bs
    df_bs = pd.read_csv(bs_csv)
    assert df_bs["date"].tolist() == ["2026-08-21", "2026-08-28"]
    assert "2026-08-24" not in df_bs["date"].tolist()
    assert 999.0 not in df_bs["close"].tolist()


def test_p1_mcp_000016_halt_dirty_bar_and_missing_resumption_switches_or_no_csv(monkeypatch, tmp_path):
    """P1: 000016 主源仅返 08-21 + 08-24(close=999) 且缺复牌日 08-28 → 备源完整则切源写 2 行；无完整备源则报错且不落盘 CSV。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    monkeypatch.delenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", raising=False)
    monkeypatch.delenv("LOCAL_DATASOURCE_LISTING_DATES_FILE", raising=False)

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    missing_resumption_df = pd.DataFrame({
        "date": ["2026-08-21", "2026-08-24"],
        "open": [4.0, 999.0],
        "high": [4.1, 999.0],
        "low": [3.9, 999.0],
        "close": [4.05, 999.0],
        "volume": [10000.0, 0.0],
    })
    clean_full_df = pd.DataFrame({
        "date": ["2026-08-21", "2026-08-28"],
        "open": [4.0, 4.4],
        "high": [4.1, 4.5],
        "low": [3.9, 4.2],
        "close": [4.05, 4.45],
        "volume": [10000.0, 20000.0],
    })

    # 1) 主源新浪缺 08-28（带 08-24 脏行），备源腾讯完整 → 切源 1 次并写 2 行
    get_router().reset()
    tencent_calls: list[int] = []
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: missing_resumption_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: tencent_calls.append(1) or clean_full_df.copy())
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    switch_csv = tmp_path / "000016_switch.csv"
    s_ok = server.query_stock(
        ticker="000016", market="a", start_date="2026-08-21", end_date="2026-08-28",
        file_path=str(switch_csv), adjust="qfq",
    )
    assert len(tencent_calls) == 1
    assert "Rows: 2" in s_ok
    assert "Source: tencent" in s_ok
    df_ok = pd.read_csv(switch_csv)
    assert df_ok["date"].tolist() == ["2026-08-21", "2026-08-28"]
    assert "2026-08-24" not in df_ok["date"].tolist()

    # 2) 无完整备源（备源也只有停牌脏行或同样缺 08-28）→ 返回 Error calling query_stock: 且不落盘 CSV
    only_halt_df = missing_resumption_df.iloc[[1]].copy()
    get_router().reset()
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: only_halt_df.copy())

    no_csv = tmp_path / "000016_fail.csv"
    err = server.query_stock(
        ticker="000016", market="a", start_date="2026-08-21", end_date="2026-08-28",
        file_path=str(no_csv), adjust="qfq",
    )
    assert err.startswith("Error calling query_stock:")
    assert not no_csv.exists()


def test_p2_mcp_000016_april_unverified_default_then_configured_halt_and_missing_resumption(monkeypatch, tmp_path):
    """P2: 000016 默认快照仅有8月停牌，查4月28~30缺29日必须报'个券交易状态未核实'；配置4/29停牌后写2行；删30日则切源或拒收。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    april_28_30 = pd.DataFrame({
        "date": ["2026-04-28", "2026-04-30"],
        "open": [4.1, 4.2],
        "high": [4.2, 4.3],
        "low": [4.0, 4.1],
        "close": [4.15, 4.25],
        "volume": [10000.0, 12000.0],
    })
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: april_28_30.copy())

    # 步骤 A：默认快照（仅有 8 月停牌，不知道 4/29）→ 拒绝落盘且诚实报"个券交易状态未核实"，绝不误报"已确认应有交易"
    monkeypatch.delenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", raising=False)
    monkeypatch.delenv("LOCAL_DATASOURCE_LISTING_DATES_FILE", raising=False)
    get_router().reset()
    csv_a = tmp_path / "000016_april_default.csv"
    err_a = server.query_stock(
        ticker="000016", market="a", start_date="2026-04-28", end_date="2026-04-30",
        file_path=str(csv_a), adjust="qfq",
    )
    assert not csv_a.exists()
    assert "个券交易状态未核实" in err_a
    assert "已确认应有交易" not in err_a

    # 步骤 B：通过 LOCAL_DATASOURCE_SECURITY_STATUS_FILE 加入官方 2026-04-29 停牌公告 → 成功写出 2 行（04-28、04-30）
    custom_status = tmp_path / "custom_000016_april.yaml"
    custom_status.write_text(
        'a:\n'
        '  sz000016:\n'
        '    name: 深康佳A\n'
        '    listing_date: "1992-03-27"\n'
        '    source: "SZSE 2026-04-29"\n'
        '    suspensions:\n'
        '      - start: "2026-04-29"\n'
        '        end: "2026-04-29"\n'
        '        source: "SZSE 2026-04-29 停牌公告"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", str(custom_status))
    get_router().reset()
    csv_b = tmp_path / "000016_april_configured.csv"
    res_b = server.query_stock(
        ticker="000016", market="a", start_date="2026-04-28", end_date="2026-04-30",
        file_path=str(csv_b), adjust="qfq",
    )
    assert "Rows: 2" in res_b
    df_b = pd.read_csv(csv_b)
    assert df_b["date"].tolist() == ["2026-04-28", "2026-04-30"]

    # 步骤 C1：在步骤 B 基础上删掉 04-30，备源腾讯完整 → 切源写 2 行
    only_28 = april_28_30.iloc[[0]].copy()
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: only_28.copy())
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: april_28_30.copy())
    get_router().reset()
    csv_c1 = tmp_path / "000016_april_switch.csv"
    res_c1 = server.query_stock(
        ticker="000016", market="a", start_date="2026-04-28", end_date="2026-04-30",
        file_path=str(csv_c1), adjust="qfq",
    )
    assert "Rows: 2" in res_c1
    assert "Source: tencent" in res_c1
    assert pd.read_csv(csv_c1)["date"].tolist() == ["2026-04-28", "2026-04-30"]

    # 步骤 C2：备源也缺 04-30 → 拒绝落盘（无 CSV）且不把未覆盖的 04-30 误称为已确认
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: only_28.copy())
    get_router().reset()
    csv_c2 = tmp_path / "000016_april_fail.csv"
    err_c2 = server.query_stock(
        ticker="000016", market="a", start_date="2026-04-28", end_date="2026-04-30",
        file_path=str(csv_c2), adjust="qfq",
    )
    assert not csv_c2.exists()
    assert "个券交易状态未核实" in err_c2
    assert "已确认应有交易" not in err_c2


@pytest.mark.parametrize("bad_close", ["--", None, float("nan"), float("inf"), float("-inf")])
def test_p1_mcp_stock_a_daily_sina_invalid_close_switches_and_no_backup_no_csv(monkeypatch, tmp_path, bad_close):
    """P1 ①: 新浪三天齐全但 8 日 close 为非数值/None/NaN/inf/-inf → 整源拒绝并切源至 Baostock(1次)；无备源报错且不落盘。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    bad_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": pd.Series([101.0, bad_close, 103.0], dtype=object),
        "volume": [1000.0, 1000.0, 1000.0],
    })
    bs_full_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": [101.0, 102.0, 103.0],
        "volume": [1000.0, 1000.0, 1000.0],
    })
    bs_calls: list[int] = []

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: bad_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or bs_full_df.copy())

    get_router().reset()
    ok_path = tmp_path / "sina_bad_close_ok.csv"
    res = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(ok_path), adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in res
    df = pd.read_csv(ok_path)
    assert len(df) == 3
    assert df["date"].nunique() == 3
    assert df["date"].tolist() == ["2026-12-07", "2026-12-08", "2026-12-09"]
    assert df.loc[df["date"] == "2026-12-08", "close"].iloc[0] == pytest.approx(102.0)

    # 无有效备源：返回 Error calling query_stock: 且不创建 CSV
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)
    get_router().reset()
    fail_path = tmp_path / "sina_bad_close_fail.csv"
    err = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(fail_path), adjust="qfq",
    )
    assert err.startswith("Error calling query_stock:")
    assert not fail_path.exists()


def test_p1_mcp_stock_a_daily_sina_same_day_conflict_switches_and_no_backup_no_csv(monkeypatch, tmp_path):
    """P1 ②: 新浪 8 日同时给 102.0 与 999.0(4行) → 整源拒绝并切源至 Baostock(1次)写 3 行；无备源不创建 CSV。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    conflict_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-08", "2026-12-09"],
        "open": [101.0, 102.0, 102.0, 103.0],
        "high": [102.0, 103.0, 999.0, 104.0],
        "low": [100.0, 101.0, 101.0, 102.0],
        "close": [101.0, 102.0, 999.0, 103.0],
        "volume": [1000.0, 1000.0, 1000.0, 1000.0],
    })
    bs_full_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": [101.0, 102.0, 103.0],
        "volume": [1000.0, 1000.0, 1000.0],
    })
    bs_calls: list[int] = []

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: conflict_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or bs_full_df.copy())

    get_router().reset()
    ok_path = tmp_path / "sina_conflict_ok.csv"
    res = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(ok_path), adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in res
    df = pd.read_csv(ok_path)
    assert len(df) == 3
    assert df["date"].nunique() == 3
    assert df.loc[df["date"] == "2026-12-08", "close"].iloc[0] == pytest.approx(102.0)

    # 无备源时不创建 CSV
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)
    get_router().reset()
    fail_path = tmp_path / "sina_conflict_fail.csv"
    err = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(fail_path), adjust="qfq",
    )
    assert err.startswith("Error calling query_stock:")
    assert not fail_path.exists()


def test_p1_mcp_stock_a_daily_tencent_dash_close_rejected_and_switches(monkeypatch, tmp_path):
    """P1 ③: 强制走腾讯且 8 日收盘为 '--'(经 _to_numeric 变 NaN) → 拒绝腾讯并切源至 Baostock(1次)写 3 行。"""
    from local_datasource import server
    from local_datasource.providers import sources, stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", _fail)
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)

    payload_dash = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-12-07", "101.0", "101.0", "102.0", "100.0", "100"],
                    ["2026-12-08", "102.0", "--", "103.0", "101.0", "100"],
                    ["2026-12-09", "103.0", "103.0", "104.0", "102.0", "100"],
                ]
            }
        },
    }
    monkeypatch.setattr(
        sources.requests,
        "get",
        lambda *a, **kw: type("Resp", (), {
            "raise_for_status": lambda self: None,
            "json": lambda self: payload_dash,
        })(),
    )

    bs_full_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-09"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": [101.0, 102.0, 103.0],
        "volume": [1000.0, 1000.0, 1000.0],
    })
    bs_calls: list[int] = []
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or bs_full_df.copy())

    get_router().reset()
    out_path = tmp_path / "tx_dash_close.csv"
    res = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in res
    df = pd.read_csv(out_path)
    assert len(df) == 3
    assert df["date"].nunique() == 3
    assert df.loc[df["date"] == "2026-12-08", "close"].iloc[0] == pytest.approx(102.0)


def test_p1_mcp_stock_a_daily_exact_duplicate_dedups_without_switching_and_allows_zero_vol(monkeypatch, tmp_path):
    """P1 ④: 新浪 8 日有完全相同重复行(共4行)，且 7 日 volume=0、无 amount 列 → 不切源(Baostock 0次)，写 3 行唯一日期。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    dup_df = pd.DataFrame({
        "date": ["2026-12-07", "2026-12-08", "2026-12-08", "2026-12-09"],
        "open": [101.0, 102.0, 102.0, 103.0],
        "high": [102.0, 103.0, 103.0, 104.0],
        "low": [100.0, 101.0, 101.0, 102.0],
        "close": [101.0, 102.0, 102.0, 103.0],
        "volume": [0.0, 1000.0, 1000.0, 1200.0],
    })
    assert "amount" not in dup_df.columns
    bs_calls: list[int] = []

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: dup_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or pd.DataFrame())

    get_router().reset()
    out_path = tmp_path / "sina_exact_dup.csv"
    res = server.query_stock(
        ticker="600519", market="a", start_date="2026-12-07", end_date="2026-12-09",
        file_path=str(out_path), adjust="qfq",
    )
    assert len(bs_calls) == 0
    assert "Source: sina" in res
    assert "Rows: 3" in res
    df = pd.read_csv(out_path)
    assert len(df) == 3
    assert df["date"].tolist() == ["2026-12-07", "2026-12-08", "2026-12-09"]
    assert df.loc[df["date"] == "2026-12-07", "volume"].iloc[0] == 0.0


@pytest.mark.parametrize("bad_close", ["--", float("inf")])
def test_p1_mcp_stock_a_daily_unverified_year_bad_close_not_bypassed(monkeypatch, tmp_path, bad_close):
    """P1 ⑤: 未核实年份(2023-05-08~2023-05-10, expected_days 为空)新浪 9 日 close 坏值 → 不被提前返回放过，切源至 Baostock(1次)；无备源不落盘。"""
    from local_datasource import server
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    bad_2023_df = pd.DataFrame({
        "date": ["2023-05-08", "2023-05-09", "2023-05-10"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": pd.Series([101.0, bad_close, 103.0], dtype=object),
        "volume": [1000.0, 1000.0, 1000.0],
    })
    bs_2023_df = pd.DataFrame({
        "date": ["2023-05-08", "2023-05-09", "2023-05-10"],
        "open": [101.0, 102.0, 103.0],
        "high": [102.0, 103.0, 104.0],
        "low": [100.0, 101.0, 102.0],
        "close": [101.0, 102.0, 103.0],
        "volume": [1000.0, 1000.0, 1000.0],
    })
    bs_calls: list[int] = []

    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kwargs: bad_2023_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: bs_calls.append(1) or bs_2023_df.copy())

    get_router().reset()
    ok_path = tmp_path / "unverified_2023_ok.csv"
    res = server.query_stock(
        ticker="600519", market="a", start_date="2023-05-08", end_date="2023-05-10",
        file_path=str(ok_path), adjust="qfq",
    )
    assert len(bs_calls) == 1
    assert "Source: baostock (fallback)" in res
    df = pd.read_csv(ok_path)
    assert len(df) == 3
    assert df["date"].tolist() == ["2023-05-08", "2023-05-09", "2023-05-10"]
    assert df.loc[df["date"] == "2023-05-09", "close"].iloc[0] == pytest.approx(102.0)

    # 无备源时不创建 CSV
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)
    get_router().reset()
    fail_path = tmp_path / "unverified_2023_fail.csv"
    err = server.query_stock(
        ticker="600519", market="a", start_date="2023-05-08", end_date="2023-05-10",
        file_path=str(fail_path), adjust="qfq",
    )
    assert err.startswith("Error calling query_stock:")
    assert not fail_path.exists()









def test_query_stock_post_close_pending_today_warns_instead_of_raising(monkeypatch, tmp_path):
    from datetime import datetime as real_datetime, timedelta, timezone
    from local_datasource.providers import common, stock
    from local_datasource.providers.router import get_router

    get_router().reset()
    cn_tz = timezone(timedelta(hours=8))
    monkeypatch.setattr(common, "cn_now", lambda: real_datetime(2026, 12, 28, 15, 30, 0, tzinfo=cn_tz))
    prev_df = pd.DataFrame({
        "date": ["2026-12-24", "2026-12-25"],
        "open": [1500.0, 1510.0],
        "high": [1520.0, 1530.0],
        "low": [1490.0, 1500.0],
        "close": [1510.0, 1520.0],
        "volume": [1000.0, 1100.0],
    })
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: prev_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda *a, **kw: prev_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("429")))
    monkeypatch.setattr(stock, "fetch_yahoo_daily", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("429")))
    monkeypatch.setattr(stock, "fetch_stooq_daily", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("429")))
    monkeypatch.setattr(stock, "fetch_baostock_daily", lambda *a, **kw: (_ for _ in ()).throw(ConnectionError("429")))

    out = tmp_path / "post_close.csv"
    path, summary = query_stock(
        ticker="600519", market="a", start_date="2026-12-24", end_date="2026-12-28",
        file_path=str(out), adjust="qfq",
    )
    assert "Warning:" in summary and "2026-12-28" in summary
    assert len(pd.read_csv(path)) == 2


def test_query_stock_include_adjust_factor_writes_dual_csv(monkeypatch, tmp_path):
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    get_router().reset()
    df = pd.DataFrame({
        "date": ["2026-01-05"],
        "open": [1500.0], "high": [1520.0], "low": [1490.0], "close": [1510.0], "volume": [10.0],
    })
    af = pd.DataFrame({
        "date": ["2025-06-20"],
        "fore_adjust_factor": [0.98], "back_adjust_factor": [6.7], "adjust_factor": [1.03],
    })
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: df.copy())
    monkeypatch.setattr(stock, "fetch_baostock_adjust_factor", lambda *a, **kw: af.copy())

    out = tmp_path / "600519.csv"
    path, summary = query_stock(
        ticker="600519", market="a", start_date="2026-01-05", end_date="2026-01-05",
        file_path=str(out), include_adjust_factor=True,
    )
    expected_af = tmp_path / "600519_adjust_factor.csv"
    assert expected_af.exists()
    assert "Adjust factor CSV written to" in summary
    assert len(pd.read_csv(path)) == 1
    assert len(pd.read_csv(expected_af)) == 1


def test_query_stock_unverified_missing_allows_partial_only_when_explicit(monkeypatch, tmp_path):
    from local_datasource.providers import stock
    from local_datasource.providers.router import get_router

    empty_status = tmp_path / "empty_status.yaml"
    empty_status.write_text("a: {}\n", encoding="utf-8")
    monkeypatch.setenv("LOCAL_DATASOURCE_SECURITY_STATUS_FILE", str(empty_status))
    get_router().reset()

    def _fail(*args, **kwargs):
        raise ConnectionError("429")

    sina_df = pd.DataFrame({
        "date": ["2026-11-10", "2026-11-11", "2026-11-12"],
        "open": [50.0, 51.0, 52.0],
        "high": [52.0, 53.0, 54.0],
        "low": [49.0, 50.0, 51.0],
        "close": [51.0, 52.0, 53.0],
        "volume": [1000.0, 1100.0, 1200.0],
    })
    monkeypatch.setattr(stock, "fetch_tencent_http_daily", lambda *a, **kw: sina_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_sina", lambda **kw: sina_df.copy())
    monkeypatch.setattr(stock.ak, "stock_zh_a_hist_em", _fail)
    monkeypatch.setattr(stock, "fetch_yahoo_daily", _fail)
    monkeypatch.setattr(stock, "fetch_stooq_daily", _fail)
    monkeypatch.setattr(stock, "fetch_baostock_daily", _fail)

    out = tmp_path / "unverified_partial.csv"
    path, summary = query_stock(
        ticker="688827", market="a", start_date="2026-11-09", end_date="2026-11-12",
        file_path=str(out), adjust="qfq", allow_partial=True,
    )
    assert "Warning:" in summary and "partial coverage" in summary
    assert len(pd.read_csv(path)) == 3


def test_query_stock_non_a_rejects_adjust_factor(tmp_path):
    with pytest.raises(ValueError, match="仅支持 A 股"):
        query_stock(
            ticker="AAPL", market="us", start_date="2026-01-01", end_date="2026-01-05",
            file_path=str(tmp_path / "aapl.csv"), include_adjust_factor=True,
        )


def test_stock_a_daily_baostock_candidate_disables_router_timeout():
    from local_datasource.providers import stock

    cands = stock._query_stock_a_daily(
        "600519", "2026-01-05", "2026-01-09", "20260105", "20260109", "qfq"
    )
    bs_cands = [c for c in cands if c.vendor == "baostock"]
    assert len(bs_cands) == 1
    assert bs_cands[0].use_timeout is False
