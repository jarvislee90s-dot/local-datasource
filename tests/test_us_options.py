# tests/test_us_options.py
"""美股期权 provider 离线单测：monkeypatch ``yf.Ticker``，不连网。"""
from types import SimpleNamespace

import pandas as pd
import pytest

from local_datasource.providers import us_options as uo
from local_datasource.providers.us_options import query_us_options


_EXPIRY = "2026-12-18"
_CALLS = pd.DataFrame({
    "contractSymbol": ["AAPL261218C00150000", "AAPL261218C00160000"],
    "strike": [150.0, 160.0],
    "lastPrice": [12.0, 8.0],
    "bid": [11.9, 7.9],
    "ask": [12.1, 8.1],
    "impliedVolatility": [0.25, 0.24],
    "volume": [100, 50],
    "openInterest": [1000, 800],
})
_PUTS = pd.DataFrame({
    "contractSymbol": ["AAPL261218P00150000", "AAPL261218P00160000"],
    "strike": [150.0, 160.0],
    "lastPrice": [3.0, 6.5],
    "bid": [2.9, 6.4],
    "ask": [3.1, 6.6],
    "impliedVolatility": [0.27, 0.26],
    "volume": [80, 40],
    "openInterest": [900, 700],
})


_UNSET = object()


def _patch_ticker(monkeypatch, options=(_EXPIRY, "2027-01-15"), calls=_UNSET, puts=_UNSET) -> dict:
    """替换 us_options.yf.Ticker，返回调用记录（symbol/expiry）。

    calls/puts 用哨兵区分「未传」与显式 None（yfinance 可能返回 None 的一侧）。
    """
    seen: dict = {}
    calls = _CALLS.copy() if calls is _UNSET else calls
    puts = _PUTS.copy() if puts is _UNSET else puts

    class FakeTicker:
        def __init__(self, symbol):
            seen["symbol"] = symbol

        @property
        def options(self):
            return list(options)

        def option_chain(self, expiry):
            seen["expiry"] = expiry
            return SimpleNamespace(calls=calls, puts=puts)

    monkeypatch.setattr(uo.yf, "Ticker", FakeTicker)
    return seen


# ---------- expiries ----------

def test_expiries_outputs_symbol_and_expiry(monkeypatch, tmp_path):
    seen = _patch_ticker(monkeypatch, options=(_EXPIRY, "2027-01-15"))
    path, summary = query_us_options(" aapl ", "expiries", str(tmp_path / "exp.csv"))
    assert seen["symbol"] == "AAPL", "symbol 应 strip+upper 后查询"
    out = pd.read_csv(path)
    assert list(out.columns) == ["symbol", "expiry"]
    assert out["symbol"].tolist() == ["AAPL", "AAPL"]
    assert out["expiry"].tolist() == [_EXPIRY, "2027-01-15"]
    assert "Rows: 2" in summary


def test_expiries_empty_raises(monkeypatch, tmp_path):
    _patch_ticker(monkeypatch, options=())
    with pytest.raises(ValueError, match="No options expiries"):
        query_us_options("AAPL", "expiries", str(tmp_path / "exp.csv"))


# ---------- chain ----------

def test_chain_all_merges_calls_and_puts(monkeypatch, tmp_path):
    seen = _patch_ticker(monkeypatch)
    path, _ = query_us_options("AAPL", "chain", str(tmp_path / "chain.csv"), expiry=_EXPIRY)
    assert seen["expiry"] == _EXPIRY
    out = pd.read_csv(path)
    assert len(out) == 4
    assert out["option_type"].tolist() == ["call", "call", "put", "put"]
    assert (out["expiry"] == _EXPIRY).all()
    for col in ("strike", "bid", "ask", "impliedVolatility", "volume", "openInterest"):
        assert col in out.columns


@pytest.mark.parametrize("option_type", ["call", "put"])
def test_chain_filters_by_option_type(monkeypatch, tmp_path, option_type):
    _patch_ticker(monkeypatch)
    path, _ = query_us_options(
        "AAPL", "chain", str(tmp_path / f"{option_type}.csv"),
        expiry=_EXPIRY, option_type=option_type,
    )
    out = pd.read_csv(path)
    assert len(out) == 2
    assert set(out["option_type"]) == {option_type}


def test_chain_requires_expiry(monkeypatch, tmp_path):
    _patch_ticker(monkeypatch)
    with pytest.raises(ValueError, match="expiry"):
        query_us_options("AAPL", "chain", str(tmp_path / "chain.csv"))


def test_chain_empty_raises(monkeypatch, tmp_path):
    _patch_ticker(monkeypatch, calls=pd.DataFrame(), puts=pd.DataFrame())
    with pytest.raises(ValueError, match="No option chain"):
        query_us_options("AAPL", "chain", str(tmp_path / "chain.csv"), expiry=_EXPIRY)


@pytest.mark.parametrize("calls,puts,expected_type", [
    (None, _PUTS, "put"),
    (_CALLS, None, "call"),
])
def test_chain_all_returns_present_side_when_other_is_none(
    monkeypatch, tmp_path, calls, puts, expected_type,
):
    """option_type=all 时 calls/puts 单侧为 None → 返回有数据的一侧。"""
    _patch_ticker(monkeypatch, calls=calls, puts=puts)
    path, _ = query_us_options("AAPL", "chain", str(tmp_path / "one_side.csv"), expiry=_EXPIRY)
    out = pd.read_csv(path)
    assert len(out) == 2
    assert set(out["option_type"]) == {expected_type}


def test_chain_both_none_raises(monkeypatch, tmp_path):
    _patch_ticker(monkeypatch, calls=None, puts=None)
    with pytest.raises(ValueError, match="No option chain"):
        query_us_options("AAPL", "chain", str(tmp_path / "none.csv"), expiry=_EXPIRY)


def test_chain_filtered_side_none_raises(monkeypatch, tmp_path):
    """option_type=call 且 calls=None → 不能拿 puts 顶替，明确报错。"""
    _patch_ticker(monkeypatch, calls=None, puts=_PUTS)
    with pytest.raises(ValueError, match="No option chain"):
        query_us_options(
            "AAPL", "chain", str(tmp_path / "call.csv"),
            expiry=_EXPIRY, option_type="call",
        )


@pytest.mark.parametrize("expiry", ["2026/12/18", "2026-13-01", "2026-02-30", "not-a-date"])
def test_chain_invalid_expiry_format_raises(monkeypatch, tmp_path, expiry):
    _patch_ticker(monkeypatch)
    with pytest.raises(ValueError, match="expiry 需为 YYYY-MM-DD"):
        query_us_options("AAPL", "chain", str(tmp_path / "bad_expiry.csv"), expiry=expiry)


# ---------- 参数校验 ----------

def test_empty_symbol_raises(monkeypatch, tmp_path):
    _patch_ticker(monkeypatch)
    with pytest.raises(ValueError, match="symbol"):
        query_us_options("   ", "expiries", str(tmp_path / "exp.csv"))


def test_invalid_kind_raises(monkeypatch, tmp_path):
    _patch_ticker(monkeypatch)
    with pytest.raises(ValueError, match="Unsupported kind"):
        query_us_options("AAPL", "bogus", str(tmp_path / "x.csv"))  # type: ignore[arg-type]


def test_invalid_option_type_raises(monkeypatch, tmp_path):
    _patch_ticker(monkeypatch)
    with pytest.raises(ValueError, match="Unsupported option_type"):
        query_us_options(
            "AAPL", "chain", str(tmp_path / "x.csv"),
            expiry=_EXPIRY, option_type="straddle",  # type: ignore[arg-type]
        )
