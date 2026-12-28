"""Offline unit tests for query_cn_meta."""
from __future__ import annotations

import pandas as pd
import pytest

from local_datasource.providers import cn_meta
from local_datasource.providers.router import get_router


def test_cn_meta_adjust_factor(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cn_meta,
        "fetch_baostock_adjust_factor",
        lambda bs_code, start_date=None, end_date=None: pd.DataFrame({
            "date": ["2024-06-19", "2025-06-20"],
            "fore_adjust_factor": [0.95, 0.98],
            "back_adjust_factor": [6.5, 6.7],
            "adjust_factor": [1.02, 1.03],
        }),
    )
    out = str(tmp_path / "af.csv")
    path, summary = cn_meta.query_cn_meta(
        kind="adjust_factor",
        ticker="600519",
        start_date="2024-01-01",
        end_date="2026-01-01",
        file_path=out,
    )
    df = pd.read_csv(path)
    assert list(df.columns) == ["date", "fore_adjust_factor", "back_adjust_factor", "adjust_factor"]
    assert len(df) == 2
    assert "baostock" in summary


def test_cn_meta_adjust_factor_requires_ticker(tmp_path):
    with pytest.raises(ValueError, match="ticker"):
        cn_meta.query_cn_meta(kind="adjust_factor", file_path=str(tmp_path / "x.csv"))


def test_cn_meta_constituents_fallback_to_csindex_when_no_date(monkeypatch, tmp_path):
    get_router().reset()
    monkeypatch.setattr(
        cn_meta,
        "fetch_baostock_constituents",
        lambda idx, date=None: (_ for _ in ()).throw(TimeoutError("baostock hang")),
    )
    monkeypatch.setattr(
        cn_meta.ak,
        "index_stock_cons_csindex",
        lambda symbol: pd.DataFrame({
            "日期": ["2026-12-25", "2026-12-25"],
            "成分券代码": ["600519", "000001"],
            "成分券名称": ["贵州茅台", "平安银行"],
        }),
    )
    out = str(tmp_path / "hs300.csv")
    path, summary = cn_meta.query_cn_meta(kind="hs300_cons", file_path=out)
    df = pd.read_csv(path, dtype={"code": str})
    assert list(df.columns) == ["update_date", "code", "code_name"]
    assert df["code"].tolist() == ["sh.600519", "sz.000001"]
    assert "csindex (fallback)" in summary


def test_cn_meta_constituents_with_date_does_not_fallback_to_latest(monkeypatch, tmp_path):
    get_router().reset()
    called = []
    monkeypatch.setattr(
        cn_meta,
        "fetch_baostock_constituents",
        lambda idx, date=None: (_ for _ in ()).throw(TimeoutError("baostock hang")),
    )
    monkeypatch.setattr(
        cn_meta.ak,
        "index_stock_cons_csindex",
        lambda symbol: called.append(symbol),
    )
    with pytest.raises(ValueError):
        cn_meta.query_cn_meta(kind="hs300_cons", date="2020-06-30", file_path=str(tmp_path / "h.csv"))
    assert called == []


def test_cn_meta_industry(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cn_meta,
        "fetch_baostock_industry",
        lambda bs_code=None, date=None: pd.DataFrame({
            "update_date": ["2026-12-21"],
            "code": ["sh.600519"],
            "code_name": ["贵州茅台"],
            "industry": ["C15酒、饮料和精制茶制造业"],
            "industry_classification": ["证监会行业分类"],
        }),
    )
    path, _ = cn_meta.query_cn_meta(kind="industry", ticker="600519", file_path=str(tmp_path / "ind.csv"))
    df = pd.read_csv(path)
    assert len(df) == 1
    assert df.loc[0, "code"] == "sh.600519"
