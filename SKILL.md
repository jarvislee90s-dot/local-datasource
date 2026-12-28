---
name: local-datasource
description: |
  当用户需要查询 A股/港股/美股行情、美股/ETF/全球资产价格（含分钟线与盘前盘后）、美股期权链（到期日/calls/puts）、世界银行宏观经济指标、arXiv 学术论文、中国境内债券（国债收益率/信用债发行/交易所行情）、可转债（一览/条款/历史K线/发行人财务）、国内期货、指数、A股ETF、期权（月份/清单/日线）、个股分钟、全球利率与波动率（美债收益率/美联储利率/美元指数/VIX）、汇率（中间价/中行牌价/离岸/交叉盘）、商品现货（上金所贵金属/生意社大宗含基差）、交易规则参数（印花税/涨跌幅/保证金比例/T+1 等按 as_of 生效区间取当日生效值），或把多份行情 CSV 按日期对齐合并，或把股票/债券的名称/简称/全称/发行人归一化为代码，并且希望数据从本地直接获取、不经过第三方云中转、不消耗外部平台额度时，必须优先使用本 skill。
  即使未明确提到 local-datasource 或 MCP，只要对话中出现「查股价」、「金价走势」、「GDP 数据」、「arXiv 论文」、「国债收益率」、「可转债条款」、「IM主连走势」、「中证1000点位」、「510300分钟线」、「IO期权合约」、「美股期权链」、「AAPL 隐含波动率」、「茅台的股票代码」、「成都东方广益的债」、「美债收益率」、「美联储利率」、「美元指数」、「VIX」、「汇率中间价」、「黄金现货」、「基差」、「对齐合并多份行情CSV」、「印花税」、「涨跌幅」、「保证金比例」、「T+1」、「交易规则参数」等需求，都应先尝试通过本 skill 完成。
compatibility: |
  需要本地安装 local-datasource 包（`uv sync --locked` 或 `pip install -e .`）并保证 `local-datasource` 命令可用。
  依赖 Python 3.11.5+、akshare、yfinance、wbgapi、arxiv、mcp、pandas、pyyaml、requests。绘图类任务还需 matplotlib。
---

# Local Datasource — Agent 操作手册

本 skill 通过本地 MCP server 提供 18 个数据查询 tool。Agent 的核心职责是：
**理解用户意图 → 选择合适工具 → 构造参数 → 解释返回结果**。
数据的实际获取与 CSV 落盘由 MCP server 完成。项目介绍、架构、安装、配置、调用示例见 `README.md`。

## 一、何时使用

- 用户要查股票/ETF/商品/债券/可转债的历史价格或走势。
- 用户要查宏观经济指标（GDP、CPI、利率、人口）。
- 用户要查 arXiv 论文。
- 用户给了**公司名称/发行人名称**（非代码），要查对应股票或债券。
- 用户要求「本地调用」、「免费 API」、「不登录」。
- 用户要查期货、指数、ETF、期权的行情/合约清单,或个股/指数/ETF 分钟线。
- 用户要查美股分钟线/盘前盘后或外盘期货/指数行情，或美股期权链。

不触发：分析本地已有文件（CSV/Excel/PDF）；明确要求付费 API（Wind/Bloomberg）且未授权本地替代。

## 二、工具速查

| 用户需求 | 选用工具 | 说明 |
|---|---|---|
| A 股 / 港股 / 美股 行情 | `query_stock` | 日线（A/HK/US）+ A股分钟；支持前/后复权 |
| 美股 / ETF / 海外指数 快速查 | `query_yfinance` | 默认 akshare；分钟线/盘前盘后/外盘（后缀 `=F`/`=X`、前缀 `^`）自动走 yfinance |
| 世界银行宏观指标 | `query_worldbank` | 指标代码 + 国家代码 |
| arXiv 论文 | `query_arxiv` | 关键词、排序、max_results |
| 国债收益率曲线 / 信用债发行信息 / 交易所行情 | `query_bond` | kind 分流；issue_info 支持 bond_code 或 bond_issue |
| 可转债一览 / 条款 / 历史K线 / 发行人财务 | `query_convertible_bond` | kind 分流；issuer_finance 支持正股代码直查 |
| 股票名称（简称/全称）→ 代码候选 | `resolve_stock_code` | 新浪 suggest API（支持全称），降级 akshare 全表简称；多候选择一再调 query_stock |
| 多资产归一化对比 | 组合调用上述工具 → Agent 用 pandas/matplotlib | 见工作流 5 |
| 国内期货（单合约/主连，日线/分钟，合约清单） | `query_futures` | kind 分流；主连日线全历史（自上市日或 2005-01-04 起）；分钟约 4 交易日 |
| 国内指数（沪深/中证系列，日线/分钟） | `query_index` | 000/399 走新浪；930xxx 走中证官网（慢约 10 秒，无分钟） |
| A股场内 ETF（日线/分钟） | `query_etf` | 日线自约 2012 年，无复权；分钟约 8 交易日 |
| 期权（ETF/股指期权：月份/清单/日线） | `query_options` | 先 months/contracts 找代码再 hist 查日线；仅日线 |
| 美股期权链（到期日/calls/puts） | `query_us_options` | 先 expiries 得到期日，再 chain 查期权链 |
| 全球利率与波动率（美债收益率/美联储 EFFR/美元指数/VIX） | `query_global_rates` | kind 分流；us_treasury 选 tenure，短端仅近 1000 交易日 |
| 汇率（中间价/中行牌价/离岸 USDCNH/交叉盘） | `query_fx` | kind 分流；mid 单位 100 外币；bochina 起止日期必填且较慢 |
| 商品现货（上金所贵金属/生意社大宗含基差） | `query_spot` | kind 分流；sge 品种必填；sy 起止必填且单次最长 1 年 |
| 多份行情 CSV 对齐合并成宽表 | `align_series` | 纯本地不联网；outer/inner、前向填充、周月重采样 |
| 交易规则参数（印花税/涨跌幅/保证金/T+1…按 as_of 生效区间） | `query_trading_rules` | 8 类市场；commodity_futures 返回引导；不传 as_of=现行值 |
| A 股复权因子 / 历史指数成分股 / 证监会行业分类 | `query_cn_meta` | Baostock 隔离子进程；最新成分股支持回退中证官网 |

## 输入归一化总则（重要）

用户给金融标的时，可能贴代码、简称、全称或发行人名。Agent **调用 tool 前先按下表归一化输入**，不要把原始输入直接塞参数。

| 品种 | 用户输入 | Agent 动作 |
|---|---|---|
| 股票 | 公司简称（如茅台） | `resolve_stock_code(keyword=简称)` → 候选 → 选代码 → `query_stock` |
| 股票 | 公司全称（如贵州茅台酒股份有限公司） | `resolve_stock_code(keyword=全称)` → 新浪从关联字段提取代码；空则提示用户提供简称 |
| 股票 | 已是代码（如 600519） | 直接 `query_stock` |
| 可转债 | 某公司转债 | `query_convertible_bond(kind=overview, keyword=正股简称)` → 该公司转债 |
| 可转债 | 转债代码 | 直接 `query_convertible_bond(kind=history, symbol=...)` |
| 标债 | 发行人名（如成都东方广益） | `query_bond(kind=issue_info, bond_issue=发行人)` → 最新一只债代码 → 继续查 |
| 标债 | 具体债代码/简称（如 2180495.IB） | `query_bond(kind=issue_info, bond_code=...)` |
| 发行人财务 | 任意债代码/发行人名 | 先归一化到代码 → `query_convertible_bond(kind=issuer_finance, ...)` |
| 期货 | 合约/主连（如 IM2612/IM0/IM主连） | 直接 `query_futures`，大小写与"主连"自动归一 |
| 期货 | 品种名（如 IM、螺纹钢） | 品种代码 `query_futures(kind=contracts, symbol=IM)` 查挂牌合约 |
| 指数 | 代码（如 000852/930050/sh000300） | 直接 `query_index`；930/95 开头自动走中证官网源 |
| ETF | 代码（如 510300/159915） | 直接 `query_etf`，前缀自动补 |
| 期权 | 标的名（如 IO、50ETF 期权） | `query_options(kind=months/contracts, underlying=...)` → 合约代码 → `kind=hist` |

**关键边界:**
- 股票全称反查靠新浪 suggest API（从关联字段提取 sh/sz+6 位代码）；城投/非上市发行人无上市股票，返回空候选（正常），应提示用户。
- 标债按发行人查只返回**最新一只**（按发行日期），非全部列表；需全部时让用户明确要求。
- 银行间债（.IB）/交易所信用债的发行人若为城投/非上市，`issuer_finance` 返回引导性提示（免费层无财务）。
- 分钟数据深度受免费源限制（期货约 4 交易日、腾讯系约 8 交易日、Yahoo 1m 约 7 天 / 5-15-30m 约 60 天 / 60m 约 730 天），请求超出覆盖会**报错并提示补数**（从 Wind/终端导出 Excel），不要把残缺数据当完整历史用；中证官网源慢约 10 秒且无分钟；ETF 日线无复权；境内期权仅日线。期货主连日线是全历史（自品种上市日或 2005-01-04 取较早，共 83 个主连品种；IF0 特例仅自 2017-01-17 起），可放心拉长区间。
- 美股期权链走 yfinance（免 key）：`query_us_options` 先用 `kind=expiries` 拿到期日，再 `kind=chain` 查 calls/puts；无期权/无数据的标的会明确报错。

## 自然语言 → 参数映射约定

1. **相对时间换算**：将"近一年""今年以来""最近3天"等换算为 `YYYY-MM-DD`。请求分钟线前先核对 4~8 交易日覆盖上限，明显超出时直接告知用户，不盲目调用。
2. **输出路径策略**：`resolve_stock_code`、`query_trading_rules`、`query_options` 支持省略 `file_path`（自动落盘至 `output.default_dir` 并在摘要中展示≤20行完整结果）；其余工具若用户未指定保存位置，统一使用语义化路径（如 `./output/<symbol>_<kind>.csv`），避免硬编码 `/tmp` 引发跨平台路径问题。
3. **加工制表 / 制图 / HTML 看板**：当用户不仅要原始数据，还要"对齐合并""算回撤/收益率""画走势图/基差图"或"生成 HTML 报告"时，先调用查询工具落盘，多资产场景优先用 `align_series` 合并宽表，再用 `pandas`/`matplotlib` 或生成单文件 HTML 看板（产物结构可参考 `samples/generate_samples.py`）。
4. **单位与口径防错**：
   - `query_fx(kind="mid")` 返回 **100 外币 = X 人民币**，向用户汇报或参与换算时须主动除以 100 或注明单位；
   - `query_stock` A 股 `turnover` 为小数（`0.0036` 即 `0.36%`）。
5. **慢接口与限流保护**：`query_bond(issue_info)` 首次查询约 75 秒（同会话 10 分钟内复用内存防抖缓存），`query_index(930xxx)` 约 10 秒，`query_spot(sy)` / `query_fx(bochina)` 长区间较慢——调用前可简短提示耗时，**切勿因等待而中断并频繁重试**（易触发货币网 HTTP 421）。

### 默认频率推导与防拉爆规范

未显式指定频率时，按用户提问的时间跨度与分析意图自动推导最省额度且满足粒度的参数：

| 时间跨度 / 意图 | 推荐频率参数 | 说明 |
|---|---|---|
| 当天 / 近 1~5 天盘中异动、日内波动 | `period="min"`, `freq="1"` 或 `"5"` | 高频短窗（`query_yfinance` 对应 `interval="1m"/"5m"`） |
| 近 1~4 周波段细节 | `period="min"`, `freq="30"` 或 `"60"`（或直接 `daily`） | 兼顾波段颗粒度与单次请求体积 |
| 1 个月 ~ 3 年趋势 / 回测 | `period="daily"`（默认） | 默认首选，单次请求最省额度 |
| 3 年以上长周期 / 跨资产宏观对比 | `period="daily"` + `align_series(resample="week"/"month")` | 先取日线再本地重采样转周线/月线 |

- **高频前置防拉爆护栏**：分钟线/小时线在发起网络请求前会做跨度校验——`1m` ≤ 10 天、`5/15/30m` ≤ 60 天、`60m/1h` ≤ 180 天；超限时零请求直接拦截报错，并给出缩短区间或降频为日线的替代建议。
- **多源自动故障切换**：内置免注册、免 API Key 的多源路由（境内新浪 / 东财 / 腾讯 / 搜狐 / Baostock + 境外 Yahoo / Stooq），主源限流或不可用时自动切换备源，返回摘要中的 `Source:` 字段会标注实际命中源。

## 三、各工具要点

> 调用示例（JSON）见 `README.md` § 调用数据案例。

### `query_stock` — A/HK/US 股票
- **必填**：`ticker`（A 股 `600519` / 港股 `00700` / 美股 `AAPL`）、`market`（`a`/`hk`/`us`）、`start_date`、`end_date`（`YYYY-MM-DD`）、`file_path`
- **可选**：`adjust`（`qfq` 默认 / `hfq` / `none`，仅日线）、`period`（`daily` 默认 / `min`，min 仅 A 股）、`freq`（分钟粒度 `1/5/15/30/60`，默认 1）
- **注意**：A 股/港股代码不带 `.SH`/`.SZ`/`.HK` 后缀，程序自动补齐。A 股日线含 `turnover`（换手率，小数，0.0036 即 0.36%）、`outstanding_share`（流通股本）、`amount`（成交额），筹码分布等衍生计算可直接使用。分钟约 8 个交易日深度，请求更早区间会明确报错并提示从 Wind/终端导出补数。

### `query_futures` — 国内期货
- **必填**：`symbol`（合约 `IM2612` / 主连 `IM0` / 品种 `IM`（kind=contracts））、`file_path`
- **可选**：`kind`（`hist` 默认 / `contracts`）、`period`（`daily` 默认 / `min`）、`freq`、`start_date`/`end_date`（min 必填）、`trade_date`（contracts，默认今天）
- **注意**：单合约与主连日线均为全历史（主连自品种上市日或 2005-01-04 取较早，共 83 个主连品种；IF0 特例仅自 2017-01-17 起），输出同一组 8 列（date..settle）；主连接口新浪源；分钟约 4 个交易日，超覆盖报错并给补数指引。contracts 走交易所官方挂牌表。

### `query_index` — 国内指数
- **必填**：`symbol`（`000852`/`sh000300`/`930050`）、`file_path`
- **可选**：`period`（`daily` 默认 / `min`）、`freq`、`start_date`/`end_date`（min 必填）
- **注意**：000/399 走新浪（日线自 2014 起）；`93xxxx/95xxxx` 中证系列走中证官网（慢约 10 秒，**无分钟数据**）。分钟约 8 个交易日，超覆盖报错。

### `query_etf` — A股场内 ETF
- **必填**：`symbol`（`510300`/`sh510300`）、`file_path`
- **可选**：`period`（`daily` 默认 / `min`）、`freq`、`start_date`/`end_date`（min 必填）
- **注意**：日线自约 2012 年，**无复权**（原始价）；分钟约 8 个交易日，超覆盖报错。

### `query_options` — 期权
- **必填**：`kind`（`months`/`contracts`/`hist`）、`file_path`；months/contracts 需 `underlying`（`50ETF`/`300ETF`/`500ETF`/`科创50ETF`/`IO`/`HO`/`MO`）；hist 需 `symbol`（如 `10003889`/`IO2706-P-5600`）
- **可选**：`start_date`/`end_date`（hist）、`trade_date`（contracts/CFFEX）
- **注意**：**仅日线**。先用 months/contracts 找合约代码，再 hist 查走势。合约代码宽容格式（`IO2706-P-5600` = `io2706p5600`）。

### `query_us_options` — 美股期权
- **必填**：`symbol`（标的如 `AAPL`/`SPY`）、`kind`（`expiries` 到期日清单 / `chain` 期权链）、`file_path`
- **可选**：`expiry`（`YYYY-MM-DD`，chain 必填）、`option_type`（`all` 默认 / `call` / `put`）
- **注意**：走 yfinance 免 key。先 `kind=expiries` 拿到期日，再 `kind=chain` 查单到期日 calls/puts（含行权价/买卖价/隐含波动率/成交量/持仓量）；无期权或空链明确报错。

### `query_yfinance` — 美股/全球资产
- **必填**：`ticker`（`AAPL`/`SPY`/`GLD`，外盘期货 `GC=F`、外汇 `EURUSD=X`、指数 `^GSPC`）、`file_path`
- **可选**：`period`（`1d`/`1mo`/`1y`/`max` 等）、`start_date`/`end_date`（与 period 二选一）、`use_yfinance`（默认 false 用 akshare）、`interval`（`1m/5m/15m/30m/60m/1h/1d`，默认 1d）、`prepost`（盘前盘后，默认 false）
- **注意**：默认 akshare（免 key 更稳）；`interval != 1d`、`prepost=true` 或 ticker 以 `=F`/`=X` 结尾、以 `^` 开头时自动走 yfinance，无需显式 `use_yfinance`。分钟线免费深度有限（1m 约 7 天、5/15/30m 约 60 天、60m 约 730 天），超出覆盖报错并给补数指引；仅支持单个 ticker（不接受空白/逗号分隔多标的）。日期参数需成对提供且 start_date ≤ end_date。

### `query_worldbank` — 世界银行宏观指标
- **必填**：`indicator`（如 `NY.GDP.MKTP.CD`）、`country`（`CHN`/`CHN,USA`/`all`）、`start_year`、`end_year`、`file_path`
- **注意**：不确定指标代码时先向用户确认，或用 GDP 试探。

### `query_arxiv` — 学术论文
- **必填**：`query`、`file_path`
- **可选**：`max_results`（默认 10）、`sort_by`（`relevance` 默认 / `submitted` / `last_updated`）

### `query_bond` — 中国境内债券
- **必填**：`kind`（`yield_curve`/`issue_info`/`credit_daily`）、`file_path`
- **可选**：`start_date`/`end_date`（yield_curve/credit_daily 必填）、`bond_code`（issue_info 必填之一，如 `2180495.IB`/`2180495`，精确匹配单只）、`bond_issue`（issue_info 必填之一，发行人名如 `成都东方广益`，与 `bond_code` 互斥，返回最新一只债）、`symbol`（credit_daily 必填，如 `sh019623`）
- **注意**：`issue_info` 的 `bond_code` 与 `bond_issue` 互斥；给发行人名时按发行日期降序返回最新一只债代码。`2180495.IB` 已做精确过滤，不误命中同号段存单。
- **已知限制**：akshare 免费层无 中债估值 YTM/全价、赎回回售条款详情、剩余期限、城投发行人财务。

### `query_convertible_bond` — 可转债
- **必填**：`kind`（`overview`/`terms`/`history`/`issuer_finance`）、`file_path`
- **可选**：`symbol`（history 必填，如 `sz128039`，支持纯数字补前缀）、`start_date`/`end_date`（history 必填）、`period`（`daily`/`min`，默认 daily）、`bond_code`/`stock_code`（issuer_finance 二选一）、`report_type`（`资产负债表`/`利润表`/`现金流量表`，默认资产负债表）、`keyword`（overview 可选，字面过滤非正则）
- **注意**：`terms` 返回集思录可转债强赎条款表（含强赎状态/到期日/最后交易日），不含回售/下修/剩余期限字段。城投/非上市发行人 `issuer_finance` 返回引导性提示而非报错。
- **issuer_finance 输入判定**：给银行间债(.IB)/交易所信用债(非转债) → 走 `bond_code`，返回非上市提示；给转债代码 → 走 `bond_code`，自动解析正股返回报表；给正股代码（如 `sh603938`）→ 走 `stock_code` 直查（最快）；给发行人名 → 先 `query_bond(bond_issue=...)` 归一化到债代码再判定。

### `resolve_stock_code` — 股票名称→代码
- **必填**：`keyword`（股票简称或全称，如 `茅台`/`贵州茅台酒股份有限公司`）、`file_path`
- **注意**：首选新浪 suggest API（简称精确命中、全称从关联字段提取代码）；新浪失败降级 akshare `stock_zh_a_spot_em()` 全表简称 contains（仅简称有效）。城投/非上市发行人返回空候选（正常），提示用户改用简称或直接给代码。多候选时择一再调 `query_stock`。

### `query_global_rates` — 全球利率与波动率
- **必填**：`kind`（`us_treasury`/`fed_rate`/`dxy`/`vix`）、`file_path`
- **可选**：`start_date`/`end_date`（`YYYY-MM-DD`）、`tenure`（仅 us_treasury：`all` 默认 / 长端 `2y/5y/10y/30y` / 短端 `1m/3m/4m/6m/1y/7y/20y`）
- **注意**：us_treasury 长端及利差 1990 起（东财），短端源仅近 1000 交易日；fed_rate 为纽约联储 EFFR 日频（2000-07 起，免 key）；dxy 东财失败自动回退 Yahoo；vix 走 CBOE 官方直连（1990 起）。

### `query_fx` — 汇率
- **必填**：`kind`（`mid`/`bochina`/`usdcnh`/`cross`）、`file_path`；bochina 另需 `symbol`（币种中文名如 `美元`，注意是"港币"非"港元"）与起止日期；cross 需 `pair`（如 `EUR/USD`）
- **可选**：`currency`（mid 过滤币种，如 `usd,eur`，缺省全部 25 币种）、`start_date`/`end_date`
- **注意**：mid 为央行官方中间价（1994 起），单位是 **100 外币 = X 人民币**，原样不换算；bochina 长区间分页拉取较慢；usdcnh/cross 走 Yahoo，不可达时明确报错（不编造数据）。

### `query_spot` — 商品现货
- **必填**：`kind`（`sge`/`sy`）、`file_path`；sge 另需 `symbol`（如 `Au99.99`/`Ag99.99`/`Au(T+D)`）；sy 另需 `symbols`（如 `["CU","RB"]`）与起止日期
- **注意**：sge 上金所日线约 2016-12 起（约 10 年深度），输出 date/open/high/low/close；sy 生意社逐日抓取较慢，单次区间最长 1 年，输出含现货价/主力合约价/基差（`dom_basis`/`dom_basis_rate`）。

### `align_series` — 多序列对齐合并
- **必填**：`file_paths`（≥2 份本库产出的 CSV，首列为 date/datetime/日期）、`file_path`（输出路径）
- **可选**：`columns`（逐文件取值列，与 file_paths 等长，默认各取 `close`）、`names`（输出列名，默认文件名）、`align`（`outer` 默认并集 / `inner` 交集）、`fill`（`none`/`ffill` 前向填充）、`resample`（`none`/`week`/`month`）
- **注意**：纯本地计算不联网；`resample` 每期保留最后一个实际交易日（非合成的期末标签），回测日期真实可成交；`inner` 交集为空时报错并列出各序列日期范围。

### `query_trading_rules` — 交易规则参数表
- **必填**：`market`（`a`/`etf`/`cffex`/`treasury_futures`/`margin`/`option`/`hk_connect`/`commodity_futures`）、`file_path`
- **可选**：`as_of`（`YYYY-MM-DD`，缺省=今天→现行值）、`parameter`（子串过滤，如 `印花税`/`涨跌幅`，不分大小写只匹配参数名列）
- **注意**：纯本地读包内静态表，不联网；输出 12 字段（含 `value`、`effective_from`/`effective_to` 生效区间、`source`、`confidence` 等），`confidence` 四级含义：`official`=官方文号/公告、`media`=权威媒体或学术来源、`to_verify`=存疑待核、`market_estimate`=市场化参数时代参考值。`market=commodity_futures` 返回引导性提示行（商品期货参数随交易所每日结算调整，建议查交易所官网当日结算参数），**不是报错**。

## 四、标准工作流

1. **单只股票走势**：识别 market+ticker（名称先 `resolve_stock_code`）→ `query_stock` → 依据摘要中的 `Date range` 与预览核验完整性 → 按需绘图或算指标。
2. **美股/海外资产**：优先 `query_yfinance`（默认 akshare）；仅 akshare 缺失或用户指定时设 `use_yfinance=true`。
3. **美股/外盘盘中分钟线与盘前盘后**：`query_yfinance(ticker=..., interval="5m", start_date=..., end_date=..., prepost=True)` → 自动走 Yahoo Finance，超免费窗口时按 `CoverageError` 提示收窄区间或改日线。
4. **美股期权链查询**：先 `query_us_options(symbol=..., kind="expiries")` 获取到期日 → 再 `query_us_options(symbol=..., kind="chain", expiry=..., option_type="all"|"call"|"put")` 落盘期权链 CSV。
5. **宏观指标 & 论文**：`query_worldbank`（不确定指标代码时先确认或用 GDP 试探）；`query_arxiv` 整理标题/作者/PDF 链接。
6. **多资产对齐与可视化**：依次调用各查询工具落盘 CSV → 调用 `align_series`（按需 `outer`/`inner`、`ffill`、`week`/`month` 重采样）合并成宽表 → 计算区间收益/波动率/最大回撤，并用 `matplotlib` 出图或生成单文件 HTML 交互看板（参考 `samples/generate_samples.py`）。
7. **国内期权两步查询**：先 `query_options(kind=months/contracts, underlying=...)` 获取合约代码 → 再 `query_options(kind=hist, symbol=...)` 查日线。
8. **回测规则校准**：调用 `query_trading_rules(market=..., as_of=YYYY-MM-DD)` 获取当时生效的税费/涨跌幅/保证金参数（`commodity_futures` 会返回查交易所当日结算参数的引导行）。

## 五、错误处理

当 tool 返回错误（`Error calling ...` 开头）时：
1. **检查参数**：日期 `YYYY-MM-DD`？`market` 对？代码是否带多余后缀？
2. **确认数据源**：`query_yfinance` 限流/空 → 缩短 period 或 `use_yfinance=true`；分钟线报"仅覆盖/免费深度"→ 收窄起止日期或改日线；`query_stock` 无数据 → 核对代码或换市场；`query_us_options` 空 → 先 `kind=expiries` 核对标的与到期日。
3. **重试**：网络错误等几秒重试一次，不无限重试（避免触发频率限制）。
4. **上报**：重试仍失败 → 告知用户失败工具/原因/已试修复/建议下一步。**严禁编造数据**。
