# 产物样板包（`samples/`）

本目录用于展示 `local-datasource` 在自然语言驱动下可产出的各类成果物（表格、图表、交互式 HTML 看板）。

## 生成脚本

```bash
python samples/generate_samples.py          # 离线生成（内置样板数据，稳定可复现）
python samples/generate_samples.py --live   # 联网拉取最新行情后重新生成
```

## 产物清单（`samples/outputs/`）

| 产物文件 | 类型 | 对应自然语言场景 |
|---|---|---|
| `aligned_assets.csv` | 对齐宽表 | 「把紫金矿业、腾讯、AAPL 和黄金 ETF 按周对齐合并成宽表，缺失值前向填充」 |
| `performance_summary.csv` | 统计摘要表 | 「计算这 4 个资产区间的收益率、年化波动率和最大回撤，输出汇总表」 |
| `normalized_comparison.png` | 静态对比图 | 「以首日为 100 画一张多资产周频归一化走势对比图」 |
| `spot_cu_basis.csv` | 现货基差表 | 「拉取铜(CU)现货价格、主力合约价格与基差数据」 |
| `spot_basis_chart.png` | 双联基差图 | 「画出铜现货价 vs 主力合约价以及基差率柱状图」 |
| `market_dashboard.html` | HTML 交互看板 | 「生成一份带 KPI 卡片、可切换图例走势图和绩效表的 HTML 报告」 |
