"""产物样板包生成脚本：演示从本地 CSV / provider 取数到制表、出图与 HTML 交互看板的完整链路。

用法：
    python samples/generate_samples.py          # 默认离线生成样板数据，确保稳定复现
    python samples/generate_samples.py --live   # 联网拉取最新实时数据后生成产物
"""
from __future__ import annotations

import argparse
import json
import math
import tempfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from local_datasource.providers.align import align_series

ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = SAMPLES_DIR / "outputs"

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans", "Arial"]
plt.rcParams["axes.unicode_minus"] = False


def _prepare_asset_csvs(live: bool, work_dir: Path) -> tuple[list[Path], list[str]]:
    """准备用于对齐与对比的多资产 CSV（中间文件放在临时目录）。"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if live:
        from local_datasource.providers.stock import query_stock
        from local_datasource.providers.yahoo import query_yfinance

        specs = [
            ("zijin_601899", lambda p: query_stock("601899", "a", "2025-06-01", "2026-06-01", str(p))),
            ("tencent_00700", lambda p: query_stock("00700", "hk", "2025-06-01", "2026-06-01", str(p))),
            ("apple_aapl", lambda p: query_yfinance("AAPL", str(p), period="1y")),
            ("gold_gld", lambda p: query_yfinance("GLD", str(p), period="1y")),
        ]
        paths: list[Path] = []
        names: list[str] = []
        for name, fn in specs:
            out_path = work_dir / f"_raw_{name}.csv"
            fn(out_path)
            paths.append(out_path)
            names.append(name)
        return paths, names

    # 离线生成可复现的日线样板（若需真实行情请加 --live）
    dates = pd.bdate_range("2025-06-02", periods=180)
    rng = np.random.default_rng(42)
    paths = []
    names = []
    for name, drift, vol, base in [
        ("紫金矿业(601899)", 0.0012, 0.022, 17.5),
        ("腾讯控股(00700)", 0.0008, 0.019, 380.0),
        ("苹果(AAPL)", 0.0007, 0.015, 210.0),
        ("黄金ETF(GLD)", 0.0006, 0.010, 230.0),
    ]:
        rets = rng.normal(drift, vol, len(dates))
        close = base * np.cumprod(1 + rets)
        df = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "close": np.round(close, 2)})
        p = work_dir / f"_raw_{name}.csv"
        df.to_csv(p, index=False, encoding="utf-8-sig")
        paths.append(p)
        names.append(name)
    return paths, names


def _build_spot_basis_df() -> pd.DataFrame:
    """构造或读取商品现货与基差样板数据（对应 query_spot kind=sy 输出结构）。"""
    dates = pd.bdate_range("2026-03-02", periods=65)
    rng = np.random.default_rng(7)
    futures = 78500 + np.cumsum(rng.normal(25, 380, len(dates)))
    basis = 320 + np.cumsum(rng.normal(-2, 85, len(dates)))
    spot = futures + basis
    basis_rate = np.round(basis / spot * 100, 3)
    return pd.DataFrame({
        "date": dates.strftime("%Y-%m-%d"),
        "symbol": "CU",
        "spot_price": np.round(spot, 1),
        "dom_contract_price": np.round(futures, 1),
        "dom_basis": np.round(basis, 1),
        "dom_basis_rate": basis_rate,
    })


def _compute_performance_summary(aligned_df: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """基于对齐后的宽表计算区间收益、年化波动率与最大回撤。"""
    rows = []
    for name in names:
        s = aligned_df[name].dropna().astype(float)
        rets = s.pct_change().dropna()
        total_ret = (s.iloc[-1] / s.iloc[0] - 1.0) * 100.0
        ann_vol = rets.std() * math.sqrt(52) * 100.0 if len(rets) > 1 else 0.0
        cum_max = s.cummax()
        max_dd = ((s / cum_max) - 1.0).min() * 100.0
        rows.append({
            "资产名称": name,
            "起始值": round(float(s.iloc[0]), 2),
            "期末值": round(float(s.iloc[-1]), 2),
            "区间收益率(%)": round(float(total_ret), 2),
            "年化波动率(%)": round(float(ann_vol), 2),
            "最大回撤(%)": round(float(max_dd), 2),
        })
    return pd.DataFrame(rows)


def _plot_normalized_comparison(aligned_df: pd.DataFrame, names: list[str], out_png: Path) -> None:
    """绘制多资产周频归一化走势图（基期=100）。"""
    fig, ax = plt.subplots(figsize=(10, 5.2), dpi=150)
    dates = pd.to_datetime(aligned_df["date"])
    palette = ["#2563eb", "#16a34a", "#ea580c", "#ca8a04"]
    for idx, name in enumerate(names):
        s = aligned_df[name].astype(float)
        norm = s / s.dropna().iloc[0] * 100.0
        ax.plot(dates, norm, label=f"{name} ({norm.iloc[-1]:.1f})", linewidth=2.0, color=palette[idx % len(palette)])
    ax.axhline(100, color="#94a3b8", linestyle="--", linewidth=1.0)
    ax.set_title("多资产周频归一化走势对比（align_series 周重采样，基期 = 100）", fontsize=12, pad=12)
    ax.set_ylabel("归一化净值（基期=100）")
    ax.grid(True, linestyle=":", alpha=0.5)
    ax.legend(loc="upper left", frameon=True)
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)


def _plot_spot_basis(spot_df: pd.DataFrame, out_png: Path) -> None:
    """绘制铜(CU)现货价格、主力合约价格与基差率双联图。"""
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6.0), dpi=150, sharex=True, gridspec_kw={"height_ratios": [2, 1]})
    dates = pd.to_datetime(spot_df["date"])
    ax1.plot(dates, spot_df["spot_price"], label="现货价 (spot_price)", color="#dc2626", linewidth=1.8)
    ax1.plot(dates, spot_df["dom_contract_price"], label="主力合约价 (dom_contract_price)", color="#2563eb", linewidth=1.8)
    ax1.set_title("铜 (CU) 现货与主力合约价格及基差率走势（样板）", fontsize=12, pad=10)
    ax1.set_ylabel("价格 (元/吨)")
    ax1.grid(True, linestyle=":", alpha=0.5)
    ax1.legend(loc="upper left")

    colors = ["#16a34a" if v >= 0 else "#dc2626" for v in spot_df["dom_basis_rate"]]
    ax2.bar(dates, spot_df["dom_basis_rate"], color=colors, alpha=0.75, width=0.8)
    ax2.axhline(0, color="#64748b", linewidth=0.9)
    ax2.set_ylabel("基差率 (%)")
    ax2.grid(True, linestyle=":", alpha=0.5)
    fig.tight_layout()
    fig.savefig(out_png)
    plt.close(fig)


def _write_html_dashboard(aligned_df: pd.DataFrame, summary_df: pd.DataFrame, names: list[str], out_html: Path) -> None:
    """生成单文件自包含 HTML 交互看板。"""
    norm_payload = {"dates": aligned_df["date"].tolist(), "series": {}}
    for name in names:
        s = aligned_df[name].astype(float)
        base = float(s.dropna().iloc[0])
        norm_payload["series"][name] = [round(float(v) / base * 100.0, 2) if pd.notna(v) else None for v in s]

    summary_records = summary_df.to_dict(orient="records")
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Local Datasource 产物样板看板</title>
  <style>
    :root {{ --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f8fafc; --muted: #94a3b8; --accent: #38bdf8; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); padding: 24px; }}
    .container {{ max-width: 1120px; margin: 0 auto; }}
    h1 {{ font-size: 22px; margin: 0 0 6px; }}
    .sub {{ color: var(--muted); font-size: 13px; margin-bottom: 20px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-bottom: 20px; }}
    .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }}
    .card .label {{ color: var(--muted); font-size: 12px; margin-bottom: 6px; }}
    .card .val {{ font-size: 22px; font-weight: 700; }}
    .pos {{ color: #4ade80; }} .neg {{ color: #f87171; }}
    .panel {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 20px; }}
    .panel h2 {{ font-size: 15px; margin: 0 0 12px; color: var(--accent); }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
    th {{ color: var(--muted); font-weight: 600; }}
    .legend {{ display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 10px; font-size: 12px; }}
    .legend-item {{ display: inline-flex; align-items: center; gap: 6px; cursor: pointer; user-select: none; }}
    .dot {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; }}
    svg {{ width: 100%; height: 320px; display: block; }}
    code {{ background: #0b1220; padding: 2px 6px; border-radius: 4px; font-size: 12px; color: #7dd3fc; }}
  </style>
</head>
<body>
  <div class="container">
    <h1>Local Datasource 产物样板看板</h1>
    <div class="sub">对应自然语言提示词：「拉取紫金矿业、腾讯、AAPL、GLD 近一年行情，按周对齐合并，计算区间收益与最大回撤，并生成交互对比看板」</div>

    <div class="grid" id="kpi-grid"></div>

    <div class="panel">
      <h2>多资产周频归一化走势（基期 = 100，点击图例可切换显示）</h2>
      <div class="legend" id="chart-legend"></div>
      <svg id="chart-svg" viewBox="0 0 960 320"></svg>
    </div>

    <div class="panel">
      <h2>绩效统计摘要表（对应 performance_summary.csv）</h2>
      <table>
        <thead><tr><th>资产名称</th><th>起始值</th><th>期末值</th><th>区间收益率(%)</th><th>年化波动率(%)</th><th>最大回撤(%)</th></tr></thead>
        <tbody id="summary-tbody"></tbody>
      </table>
    </div>
  </div>
  <script>
    const chartData = {json.dumps(norm_payload, ensure_ascii=False)};
    const summaryRows = {json.dumps(summary_records, ensure_ascii=False)};
    const colors = ["#38bdf8", "#4ade80", "#fb923c", "#facc15"];
    const active = new Set(Object.keys(chartData.series));

    const kpiGrid = document.getElementById("kpi-grid");
    const tbody = document.getElementById("summary-tbody");
    summaryRows.forEach((r) => {{
      const cls = r["区间收益率(%)"] >= 0 ? "pos" : "neg";
      const sign = r["区间收益率(%)"] >= 0 ? "+" : "";
      kpiGrid.innerHTML += `<div class="card"><div class="label">${{r["资产名称"]}}</div><div class="val ${{cls}}">${{sign}}${{r["区间收益率(%)"]}}%</div><div class="label">最大回撤 ${{r["最大回撤(%)"]}}% · 年化波动 ${{r["年化波动率(%)"]}}%</div></div>`;
      tbody.innerHTML += `<tr><td>${{r["资产名称"]}}</td><td>${{r["起始值"]}}</td><td>${{r["期末值"]}}</td><td class="${{cls}}">${{sign}}${{r["区间收益率(%)"]}}%</td><td>${{r["年化波动率(%)"]}}%</td><td class="neg">${{r["最大回撤(%)"]}}%</td></tr>`;
    }});

    function renderChart() {{
      const svg = document.getElementById("chart-svg");
      const W = 960, H = 320, padL = 48, padR = 20, padT = 18, padB = 28;
      const names = Object.keys(chartData.series).filter((n) => active.has(n));
      let minV = 100, maxV = 100;
      names.forEach((n) => chartData.series[n].forEach((v) => {{ if (v !== null) {{ minV = Math.min(minV, v); maxV = Math.max(maxV, v); }} }}));
      const span = Math.max(10, maxV - minV);
      minV -= span * 0.08; maxV += span * 0.08;
      const nPts = chartData.dates.length;
      const x = (i) => padL + (i / Math.max(1, nPts - 1)) * (W - padL - padR);
      const y = (v) => padT + (1 - (v - minV) / (maxV - minV)) * (H - padT - padB);

      let out = "";
      for (let g = 0; g <= 4; g++) {{
        const val = minV + (g / 4) * (maxV - minV);
        const yy = y(val);
        out += `<line x1="${{padL}}" y1="${{yy}}" x2="${{W - padR}}" y2="${{yy}}" stroke="#334155" stroke-dasharray="3,3" />`;
        out += `<text x="4" y="${{yy + 4}}" fill="#94a3b8" font-size="11">${{val.toFixed(0)}}</text>`;
      }}
      out += `<line x1="${{padL}}" y1="${{y(100)}}" x2="${{W - padR}}" y2="${{y(100)}}" stroke="#64748b" stroke-dasharray="5,4" />`;
      Object.keys(chartData.series).forEach((name, idx) => {{
        if (!active.has(name)) return;
        const pts = chartData.series[name].map((v, i) => v === null ? null : `${{x(i).toFixed(1)}},${{y(v).toFixed(1)}}`).filter(Boolean).join(" ");
        out += `<polyline fill="none" stroke="${{colors[idx % colors.length]}}" stroke-width="2.4" points="${{pts}}" />`;
      }});
      out += `<text x="${{padL}}" y="${{H - 6}}" fill="#94a3b8" font-size="11">${{chartData.dates[0] || ""}}</text>`;
      out += `<text x="${{W - padR - 70}}" y="${{H - 6}}" fill="#94a3b8" font-size="11">${{chartData.dates[nPts - 1] || ""}}</text>`;
      svg.innerHTML = out;
    }}

    const legend = document.getElementById("chart-legend");
    Object.keys(chartData.series).forEach((name, idx) => {{
      const el = document.createElement("span");
      el.className = "legend-item";
      el.innerHTML = `<span class="dot" style="background:${{colors[idx % colors.length]}}"></span><span>${{name}}</span>`;
      el.onclick = () => {{
        if (active.has(name) && active.size > 1) active.delete(name); else active.add(name);
        el.style.opacity = active.has(name) ? "1" : "0.4";
        renderChart();
      }};
      legend.appendChild(el);
    }});
    renderChart();
  </script>
</body>
</html>"""
    out_html.write_text(html, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 local-datasource 产物样板包")
    parser.add_argument("--live", action="store_true", help="联网拉取最新数据（默认离线复用 demos 样板）")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        asset_paths, asset_names = _prepare_asset_csvs(live=args.live, work_dir=Path(tmp))
        aligned_path = OUTPUT_DIR / "aligned_assets.csv"
        align_series(
            file_paths=[str(p) for p in asset_paths],
            file_path=str(aligned_path),
            names=asset_names,
            align="outer",
            fill="ffill",
            resample="week",
        )
    aligned_df = pd.read_csv(aligned_path, encoding="utf-8-sig")

    summary_df = _compute_performance_summary(aligned_df, asset_names)
    summary_path = OUTPUT_DIR / "performance_summary.csv"
    summary_df.to_csv(summary_path, index=False, encoding="utf-8-sig")

    _plot_normalized_comparison(aligned_df, asset_names, OUTPUT_DIR / "normalized_comparison.png")

    spot_df = _build_spot_basis_df()
    spot_df.to_csv(OUTPUT_DIR / "spot_cu_basis.csv", index=False, encoding="utf-8-sig")
    _plot_spot_basis(spot_df, OUTPUT_DIR / "spot_basis_chart.png")

    _write_html_dashboard(aligned_df, summary_df, asset_names, OUTPUT_DIR / "market_dashboard.html")
    print(f"Generated sample outputs in {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
