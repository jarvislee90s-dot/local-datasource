# tests/test_futures.py
import os
import tempfile

import pandas as pd
import pytest

from local_datasource.providers.futures import query_futures
from local_datasource.providers.router import get_router


@pytest.fixture(autouse=True)
def _reset_router():
    get_router().reset()
    yield
    get_router().reset()


# ---------- 归一化(纯函数,不连网) ----------

def test_normalize_futures_code():
    from local_datasource.providers import futures
    assert futures._normalize_futures_code("im2612") == "IM2612"
    assert futures._normalize_futures_code(" IM2612 ") == "IM2612"
    assert futures._normalize_futures_code("IM主连") == "IM0"
    assert futures._normalize_futures_code("im0") == "IM0"
    with pytest.raises(ValueError):
        futures._normalize_futures_code("不合法")


def test_exchange_of_variety():
    from local_datasource.providers import futures
    assert futures._exchange_of_variety("IM") == "CFFEX"
    assert futures._exchange_of_variety("rb") == "SHFE"
    # CZCE 活跃品种不得缺映射(实测 2026-08 挂牌表:AP 苹果/CJ 红枣/PK 花生/PL 瓶片/PR/SF 硅铁/SM 锰硅/ZC)
    for v in ["AP", "CJ", "PK", "PL", "PR", "SF", "SM", "ZC"]:
        assert futures._exchange_of_variety(v) == "CZCE", v
    with pytest.raises(ValueError, match="未识别品种"):
        futures._exchange_of_variety("XX")


def test_query_futures_invalid_kind(tmp_path):
    """非法 kind 直接报错,不得静默落入 hist 分支(与 period 校验一致的防静默降级)。"""
    with pytest.raises(ValueError, match="Unsupported futures kind"):
        query_futures(symbol="IM2612", file_path=str(tmp_path / "x.csv"), kind="contractz")


def test_normalize_futures_code_bare_variety_hints_contracts():
    """纯品种代码配 kind=hist 时,报错应提示改用 kind=contracts 查挂牌合约。"""
    from local_datasource.providers import futures
    with pytest.raises(ValueError, match="kind=contracts"):
        futures._normalize_futures_code("IM")


# ---------- hist daily(monkeypatch,不连网) ----------

def _fake_daily():
    return pd.DataFrame({
        "date": ["2026-04-20", "2026-04-21", "2026-04-22"],
        "open": [3900.0, 3910.0, 3920.0],
        "high": [3950.0, 3960.0, 3970.0],
        "low": [3880.0, 3890.0, 3900.0],
        "close": [3920.0, 3930.0, 3940.0],
        "volume": [1000, 1100, 1200],
        "hold": [5000, 5100, 5200],
        "settle": [3920.0, 3930.0, 3940.0],
    })


def test_query_futures_daily_single_contract(monkeypatch, tmp_path):
    from local_datasource.providers import futures
    monkeypatch.setattr(futures.ak, "futures_zh_daily_sina", lambda symbol: _fake_daily())
    file_path, summary = query_futures(
        symbol="im2612", file_path=str(tmp_path / "f.csv"),
        period="daily", start_date="2026-04-21", end_date="2026-04-22",
    )
    assert "Rows: 2" in summary


def test_query_futures_daily_main_uses_main_api(monkeypatch, tmp_path):
    from local_datasource.providers import futures
    called = {}

    def fake_main(symbol, start_date, end_date):
        called["symbol"] = symbol
        return pd.DataFrame({
            "日期": ["2026-08-26", "2026-08-27"],
            "开盘价": [3900.0, 3910.0], "最高价": [3950.0, 3960.0],
            "最低价": [3880.0, 3890.0], "收盘价": [3920.0, 3930.0],
            "成交量": [1000, 1100], "持仓量": [5000, 5100], "动态结算价": [3920.0, 3930.0],
        })

    monkeypatch.setattr(futures.ak, "futures_main_sina", fake_main)
    _, summary = query_futures(symbol="IM0", file_path=str(tmp_path / "main.csv"), period="daily")
    assert called["symbol"] == "IM0"
    assert "Rows: 2" in summary


def _fake_main_daily():
    return pd.DataFrame({
        "日期": ["2026-08-26", "2026-08-27", "2026-08-28"],
        "开盘价": [3900.0, 3910.0, 3920.0], "最高价": [3950.0, 3960.0, 3970.0],
        "最低价": [3880.0, 3890.0, 3900.0], "收盘价": [3920.0, 3930.0, 3940.0],
        "成交量": [1000, 1100, 1200], "持仓量": [5000, 5100, 5200],
        "动态结算价": [3921.0, 3931.0, 3941.0],
    })


def test_futures_main_continuation_columns_normalized(monkeypatch, tmp_path):
    """主连日线输出列名归一:中文上游列 → 与单合约一致的 8 个英文列(契约),值原样保留。"""
    from local_datasource.providers import futures
    monkeypatch.setattr(
        futures.ak, "futures_main_sina",
        lambda symbol, start_date, end_date: _fake_main_daily(),
    )
    file_path = str(tmp_path / "main.csv")
    _, summary = query_futures(symbol="IM0", file_path=file_path, period="daily")
    assert "Rows: 3" in summary
    df = pd.read_csv(file_path, encoding="utf-8-sig")
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "hold", "settle"]
    assert df.loc[0, "date"] == "2026-08-26"
    assert df.loc[0, "settle"] == 3921.0
    assert df.loc[2, "volume"] == 1200
    assert df.loc[1, "close"] == 3930.0


def test_futures_single_contract_columns_unchanged(monkeypatch, tmp_path):
    """单合约日线输出列名与契约文档一致(回归保护,不被主连归一改动波及)。"""
    from local_datasource.providers import futures
    monkeypatch.setattr(futures.ak, "futures_zh_daily_sina", lambda symbol: _fake_daily())
    file_path = str(tmp_path / "single.csv")
    _, summary = query_futures(symbol="IM2612", file_path=file_path, period="daily")
    assert "Rows: 3" in summary
    df = pd.read_csv(file_path, encoding="utf-8-sig")
    assert list(df.columns) == ["date", "open", "high", "low", "close", "volume", "hold", "settle"]


# ---------- hist min(守卫) ----------

def test_query_futures_min_guard_raises(monkeypatch, tmp_path):
    from local_datasource.providers import futures
    fake = pd.DataFrame({
        "datetime": ["2026-08-26 09:31:00", "2026-08-27 15:00:00"],
        "open": [1.0, 1.1], "close": [1.0, 1.1], "volume": [10, 11], "hold": [5, 6],
    })
    monkeypatch.setattr(futures.ak, "futures_zh_min_sina", lambda symbol, period: fake.copy())
    with pytest.raises(ValueError, match="补数"):
        query_futures(symbol="IM2612", file_path=str(tmp_path / "m.csv"),
                      period="min", start_date="2026-08-01", end_date="2026-08-27")


def _query_sina_minute_csv(monkeypatch, output, raw_timestamps, *, allow_partial,
                           end_date="2026-12-29"):
    from local_datasource import server
    from local_datasource.providers import futures

    raw = pd.DataFrame({"datetime": raw_timestamps, "close": range(len(raw_timestamps))})
    monkeypatch.setattr(futures.ak, "futures_zh_min_sina", lambda symbol, period: raw)
    return server.query_futures(
        symbol="IF2703", period="min", freq="5", start_date="2026-12-28",
        end_date=end_date, allow_partial=allow_partial, file_path=str(output),
    )


@pytest.mark.parametrize(("end_date", "outside"), [
    ("2026-12-29", "2026-12-30 09:30:00"),
    ("2026-12-30", "2026-12-31 09:30:00"),  # 范围回执用实际最后一根，不用请求终点
])
def test_sina_minute_csv_partial_only_exports_the_overlap(monkeypatch, tmp_path, end_date, outside):
    output = tmp_path / "partial.csv"
    inside = "2026-12-29 15:00:00"
    summary = _query_sina_minute_csv(monkeypatch, output, [outside, inside],
                                     allow_partial=True, end_date=end_date)

    assert pd.read_csv(output).to_dict("records") == [{"datetime": inside, "close": 1}]
    assert "partial coverage (2026-12-29 ~ 2026-12-29, source=sina)" in summary
    assert "请求起点 2026-12-28" in summary


def test_sina_minute_csv_no_overlap_is_not_partial_success(monkeypatch, tmp_path):
    output = tmp_path / "empty.csv"
    summary = _query_sina_minute_csv(monkeypatch, output, ["2026-12-30 09:30:00"],
                                     allow_partial=True)

    assert summary.startswith("Error calling query_futures:")
    assert "无交集" in summary
    assert not output.exists()


def test_sina_minute_csv_strict_rejects_leading_gap(monkeypatch, tmp_path):
    output = tmp_path / "strict.csv"
    summary = _query_sina_minute_csv(monkeypatch, output, ["2026-12-29 09:30:00"],
                                     allow_partial=False)

    assert summary.startswith("Error calling query_futures:")
    assert "请求起点 2026-12-28" in summary and "补数" in summary
    assert not output.exists()


def test_sina_minute_csv_full_window_remains_inclusive(monkeypatch, tmp_path):
    output = tmp_path / "full.csv"
    timestamps = ["2026-12-25 15:00:00", "2026-12-28 09:30:00",
                  "2026-12-29 15:00:00", "2026-12-30 09:30:00"]
    summary = _query_sina_minute_csv(monkeypatch, output, timestamps, allow_partial=False)

    assert "Rows: 2" in summary and "Warning:" not in summary
    assert pd.read_csv(output)["datetime"].tolist() == timestamps[1:3]


def test_query_futures_min_requires_dates(tmp_path):
    with pytest.raises(ValueError, match="period=min 需提供"):
        query_futures(symbol="IM2612", file_path=str(tmp_path / "m.csv"), period="min")


# ---------- contracts ----------

def test_query_futures_contracts(monkeypatch, tmp_path):
    from local_datasource.providers import futures
    fake = pd.DataFrame({
        "合约代码": ["IM2609", "IM2612", "IF2609", "IO2706-P-5600"],
        "合约月份": ["2609", "2612", "2609", "2706"],
        "挂盘基准价": [1.0, 1.0, 1.0, 1.0],
        "上市日": ["2026-01-01"] * 4,
        "最后交易日": ["2026-09-18", "2026-12-18", "2026-09-18", "2027-06-18"],
    })
    monkeypatch.setattr(futures.ak, "futures_contract_info_cffex", lambda date: fake.copy())
    _, summary = query_futures(symbol="IM", kind="contracts", file_path=str(tmp_path / "c.csv"))
    assert "Rows: 2" in summary


def test_query_futures_contracts_no_prefix_collision(monkeypatch, tmp_path):
    """品种前缀过滤不能混入更长前缀的品种(实测 DCE: J 会撞 JD/JM)。"""
    from local_datasource.providers import futures
    fake = pd.DataFrame({"合约代码": ["J2609", "JD2609", "JM2609"]})
    monkeypatch.setattr(futures.ak, "futures_contract_info_dce", lambda: fake.copy())
    _, summary = query_futures(symbol="J", kind="contracts", file_path=str(tmp_path / "j.csv"))
    assert "Rows: 1" in summary


def test_query_futures_daily_single_contract_one_sided_start(monkeypatch, tmp_path):
    """只给 start_date 时也应生效,不得静默返回全历史。"""
    from local_datasource.providers import futures
    monkeypatch.setattr(futures.ak, "futures_zh_daily_sina", lambda symbol: _fake_daily())
    _, summary = query_futures(symbol="IM2612", file_path=str(tmp_path / "o.csv"),
                               period="daily", start_date="2026-04-21")
    assert "Rows: 2" in summary


def test_query_futures_daily_uses_sina_only_and_enforces_8_col_contract(monkeypatch, tmp_path):
    """单合约期货日线仅走新浪（不回退缺失结算价的东财），且严格守卫 8 列契约。"""
    from local_datasource.providers import futures
    get_router().reset()

    em_called = False

    def should_not_call_em(*args, **kwargs):
        nonlocal em_called
        em_called = True
        return pd.DataFrame()

    monkeypatch.setattr(futures.ak, "futures_hist_em", should_not_call_em, raising=False)

    # 1) 新浪缺少 settle 列时，守卫拦截并直接失败，不切到东财
    bad_df = _fake_daily().drop(columns=["settle"])
    monkeypatch.setattr(futures.ak, "futures_zh_daily_sina", lambda symbol: bad_df)
    with pytest.raises(ValueError, match="所有数据源均失败"):
        query_futures(
            symbol="IM2612",
            file_path=str(tmp_path / "bad.csv"),
            period="daily",
            start_date="2026-04-21",
            end_date="2026-04-22",
        )
    assert em_called is False

    # 2) 新浪正常返回 8 列时，Source 为 sina 且列顺序严格匹配 8 列契约
    get_router().reset()
    monkeypatch.setattr(futures.ak, "futures_zh_daily_sina", lambda symbol: _fake_daily())
    file_path = str(tmp_path / "ok.csv")
    _, summary = query_futures(
        symbol="IM2612",
        file_path=file_path,
        period="daily",
        start_date="2026-04-21",
        end_date="2026-04-22",
    )
    assert "Source: sina" in summary
    df = pd.read_csv(file_path, encoding="utf-8-sig")
    assert list(df.columns)[:8] == ["date", "open", "high", "low", "close", "volume", "hold", "settle"]


def test_query_futures_min_preflight_guard_blocks_before_network(monkeypatch, tmp_path):
    """1 分钟线跨度 1 年时应在发网络请求前被高频前置护栏拦截。"""
    from local_datasource.providers import futures
    get_router().reset()

    called = False

    def should_not_call(**kwargs):
        nonlocal called
        called = True
        return pd.DataFrame()

    monkeypatch.setattr(futures.ak, "futures_zh_min_sina", should_not_call)
    with pytest.raises(ValueError, match="高频前置护栏"):
        query_futures(
            symbol="IM2612",
            file_path=str(tmp_path / "m.csv"),
            period="min",
            freq="1",
            start_date="2025-01-01",
            end_date="2026-01-01",
        )
    assert not called


# ---------- 集成(连网,SKIP_INTEGRATION=1 跳过) ----------

@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_futures_daily_im2612_integration():
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        _, summary = query_futures(symbol="IM2612", file_path=path, period="daily",
                                   start_date="2026-04-01", end_date="2026-08-28")
        assert "Rows:" in summary
    finally:
        os.unlink(path)


@pytest.mark.skipif(os.environ.get("SKIP_INTEGRATION"), reason="integration")
def test_query_futures_contracts_im_integration():
    with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as f:
        path = f.name
    try:
        _, summary = query_futures(symbol="IM", kind="contracts", file_path=path, trade_date="2026-08-27")
        assert "Rows:" in summary
    finally:
        os.unlink(path)



def test_futures_positions_cffex_summary_and_detail(monkeypatch, tmp_path):
    from local_datasource.providers import futures

    csv_text = "\n".join([
        "交易日,合约,排名,成交量排名,,,持买单量排名,,,持卖单量排名,,",
        ",,,会员简称,成交量,比上一交易日增减,会员简称,持买单量,比上一交易日增减,会员简称,持卖单量,比上一交易日增减",
        "20261225,T2703,1,中信期货,1000,50,中信期货,5000,-100,中信期货,4000,20",
        "20261225,T2703,2,国泰君安,500,-10,国泰君安,3000,200,国泰君安,2000,-50",
    ])
    raw = csv_text.encode("gbk")

    class _Resp:
        def __init__(self, status, content):
            self.status_code = status
            self.content = content

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

    def fake_get(url, headers=None, timeout=None):
        if "202612/24" in url:
            return _Resp(404, b"")
        return _Resp(200, raw)

    monkeypatch.setattr(futures.requests, "get", fake_get)

    sum_path, summary = query_futures(
        symbol="T", kind="positions", start_date="2026-12-24", end_date="2026-12-25",
        file_path=str(tmp_path / "pos.csv"),
    )
    df = pd.read_csv(sum_path)
    assert list(df.columns) == [
        "date", "symbol", "variety", "vol_top20", "long_top20", "short_top20",
        "net_long_top20", "long_chg", "short_chg", "net_chg",
    ]
    assert df.loc[0, "long_top20"] == 8000
    assert df.loc[0, "short_top20"] == 6000
    assert df.loc[0, "net_long_top20"] == 2000
    assert df.loc[0, "net_chg"] == 130
    assert "cffex" in summary

    det_path, _ = query_futures(
        symbol="T", kind="positions", trade_date="2026-12-25", detail=True,
        file_path=str(tmp_path / "pos_det.csv"),
    )
    det_df = pd.read_csv(det_path)
    assert len(det_df) == 2
    assert "vol_member" in det_df.columns

    with pytest.raises(ValueError, match="90"):
        query_futures(
            symbol="T", kind="positions", start_date="2026-01-01", end_date="2026-06-01",
            file_path=str(tmp_path / "too_long.csv"),
        )


def test_futures_min_legacy_compat_and_allow_partial(monkeypatch, tmp_path):
    from local_datasource.providers import futures
    from local_datasource.providers.router import get_router

    get_router().reset()
    monkeypatch.delattr(futures.ak, "futures_zh_min_sina", raising=False)
    monkeypatch.setattr(
        futures.ak,
        "futures_zh_minute_sina",
        lambda symbol, period: pd.DataFrame({
            "datetime": ["2026-12-24 09:30:00", "2026-12-25 15:00:00"],
            "open": [100.0, 101.0], "high": [102.0, 103.0],
            "low": [99.0, 100.0], "close": [101.0, 102.0], "volume": [10, 20],
        }),
        raising=False,
    )
    path, summary = query_futures(
        symbol="IF2703", period="min", freq="5",
        start_date="2026-12-20", end_date="2026-12-25",
        allow_partial=True, file_path=str(tmp_path / "fmin.csv"),
    )
    assert "Warning:" in summary and "partial coverage" in summary
    assert len(pd.read_csv(path)) == 2


def test_futures_daily_validates_explicit_source_and_positions_paired_dates(tmp_path):
    from local_datasource.providers.router import BusinessInputError

    with pytest.raises(BusinessInputError, match="Unsupported source"):
        query_futures(
            symbol="IF2703", kind="hist", period="daily", source="nonexistent",
            file_path=str(tmp_path / "bad_src.csv"),
        )
    with pytest.raises(ValueError, match="成对"):
        query_futures(
            symbol="T", kind="positions", start_date="2026-12-20",
            file_path=str(tmp_path / "half.csv"),
        )
