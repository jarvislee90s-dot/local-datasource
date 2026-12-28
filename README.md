# Local Datasource

一个**本地运行的 MCP（Model Context Protocol）数据服务器**。它让任何支持 MCP 的 Agent（Claude Code、Codex、Cursor、OpenCode 等）都能直接查询金融市场、宏观经济和学术论文数据，而无需第三方账号、不消耗云额度、不经过外部中继。

---

## 一句话介绍

`local-datasource` 把 `akshare`、`yfinance`、`wbgapi`、`arxiv` 等免费公开接口封装成 18 个标准 MCP tool，覆盖 A股/港股/美股/ETF/期货/指数/期权行情（含美股分钟线、盘前盘后与美股期权链）、A 股元数据（复权因子/历史成分股/行业分类）、债券与可转债（含回购定盘与中金所前 20 持仓）、全球利率与波动率（美债收益率/美联储利率/美元指数/VIX）、汇率、商品现货、带生效区间的交易规则参数表、多序列对齐合并、世界银行宏观指标与 arXiv 论文，Agent 只需要像调用本地函数一样请求数据，即可获得结构化 CSV 输出。

---

## 为什么需要这个项目

在日常投研、尽调、学术检索或自动化报告生成中，Agent 经常需要实时数据：

- 查一只股票过去一年的走势
- 对比黄金、美股、A股等多资产表现
- 拉取某个国家的 GDP/CPI 数据
- 检索某个领域的 arXiv 论文

这些需求本身并不复杂，但常见方案要么需要登录某个平台并消耗额度，要么把查询请求发到云端。`local-datasource` 希望提供一种**透明、可控、低成本**的替代方案：

- **数据请求不出本机**：适合对合规、隐私敏感的场景。
- **无需账号和额度**：基于公开接口，安装完就能用。
- **标准 MCP 协议**：不绑定任何特定 Agent，可被多家产品复用。
- **源码可见、可扩展**：增加新数据源或调整输出格式都很直接。

---

## 核心特点

- ✅ **A股 / 港股 / 美股**：日线行情，支持前复权/后复权。
- ✅ **美股 / 美股 ETF / 全球资产**：默认 `akshare` 美股接口，可回退 `yfinance`；支持分钟线（`1m/5m/15m/30m/60m/1h`）、盘前盘后（`prepost`），外盘期货（`GC=F`）/外汇（`EURUSD=X`）/指数（`^GSPC`）自动走 yfinance（A股场内 ETF 见 `query_etf`）。
- ✅ **世界银行宏观指标**：GDP、CPI、人口等。
- ✅ **arXiv 论文搜索**：标题、作者、摘要、PDF 链接结构化输出。
- ✅ **中国境内债券**：国债收益率曲线、信用债发行信息（按代码或发行人查）、交易所行情。
- ✅ **可转债**：一览含溢价率、集思录强赎条款、历史K线、发行人正股财务报表。
- ✅ **国内期货**：单合约（全历史）/主连日线与分钟、品种挂牌合约清单。
- ✅ **国内指数**：沪深指数（2014 起）与中证系列日线，沪深指数分钟。
- ✅ **A股场内 ETF**：日线（2012 起全历史）与分钟。
- ✅ **期权**：ETF 期权与股指期权（IO/HO/MO）的到期月份、合约清单、单合约日线。
- ✅ **美股期权**：到期日清单与单到期日期权链（calls/puts，含行权价/买卖价/隐含波动率/成交量/持仓量）。
- ✅ **A股个股分钟**：`query_stock(period=min)`，与日线同一入口。
- ✅ **全球利率与波动率**：美债收益率曲线、美联储 EFFR、美元指数（东财失败回退 Yahoo）、VIX（CBOE 直连）。
- ✅ **汇率**：央行官方中间价、中行牌价、离岸 USDCNH、主要货币对交叉盘。
- ✅ **商品现货**：上金所贵金属日线、生意社大宗现货（含主力合约价与基差）。
- ✅ **对齐合并**：多份本库产出的 CSV 按日期合并成宽表（支持周/月重采样），纯本地计算。
- ✅ **交易规则参数表**：印花税/过户费/涨跌幅/保证金/T+1 等参数按 `as_of` 取当日生效值（含生效区间、来源与四档置信度标注）；商品期货参数不入表、返回查交易所当日结算参数的引导。
- ✅ **金融输入归一化**：股票/债券的名称、简称、全称、发行人 → 统一代码（`resolve_stock_code` + `bond_issue`）。
- ✅ **多源自动切换与厂商级熔断**：零注册、免 API Key 的境内外多源池（新浪/东财/腾讯/搜狐/Baostock + Yahoo/Stooq/CBOE/同花顺），单源限流、超时或被 IP 拦截时自动切换备选源并按厂商冷却退避；摘要自动附带极简 `Source:` 标注。
- ✅ **内部口径大表与严格行情守卫**：跨源统一成交量（手→股）、换手率（%→小数）与复权口径；沪深 A 股日线/分钟线执行有限 OHLCV 数值校验、同日/同槽冲突拒收、已核实交易日与交易时间槽覆盖校验，并支持通过 `security_status.yaml` 接入交易所公告上市日与停复牌证据。
- ✅ **高频前置防拉爆护栏与 `allow_partial`**：分钟线请求在发往上游前自动拦截超安全跨度（默认 `1m ≤ 10 天`、`5m ≤ 60 天`、`15/30m ≤ 180 天`、`60m/1h ≤ 730 天`），支持 `source='baostock'` 放宽多年 5/15/30/60m；覆盖不足默认抛 `CoverageError`，传入 `allow_partial=True`（或在 `config.yaml` 设 `routing.allow_partial: true`）可降级返回最宽可用数据并标注 `Warning:`。
- ✅ **akshare 1.20/1.18 双版本兼容与 Baostock 隔离**：内置轻量兼容层自动适配 1.18/1.20 接口改名/改参；Baostock 走独立子进程硬超时强杀与自动切片，A 股日线默认优先纯 HTTP 腾讯源。
- ✅ **统一 CSV 输出**：每个 tool 都把结果写到 `file_path`，并返回前 5 行预览（含 `Rows/Columns/Source/Date range`）。
- ✅ **零 API Key**：所有主源、备选源与兜底库均免费免注册使用。
- ✅ **跨 Agent 复用**：标准 MCP Server，配置一条 `command` 即可接入。

---

## 适用人群

- 需要在 Agent 工作流里频繁查数据的投研、分析师、开发者。
- 不希望把查询请求发送到云端的本地优先用户。
- 想学习/定制 MCP 数据服务器实现的开发者。

---

## 快速开始

要求：Python >= 3.11.5。

```bash
# 1. 克隆并安装
git clone https://github.com/jarvislee90s-dot/local-datasource.git
cd local-datasource

# 方式 A（推荐）：uv，按 uv.lock 复现锁定环境
uv sync --locked

# 方式 B：pip
pip install -e .

# 2. 启动 MCP 服务
local-datasource            # pip 安装后
uv run local-datasource     # 或使用 uv 环境

# 3. 在 Agent 的 MCP 配置中添加
{
  "mcpServers": {
    "local-datasource": {
      "command": "local-datasource"
    }
  }
}
```

---

## 数据范围与深度一览

| 数据类型 | 工具 | 底层接口 | 支持频率 | 历史深度 / 起始时间 | 关键限制与耗时 |
|---|---|---|---|---|---|
| A股 / 港股 / 美股 | `query_stock` | 多源路由（A 股日线 7 源 / 分钟 4 源，港/美日线 5 源：新浪/东财/腾讯/搜狐/Yahoo/Stooq/Baostock） | 日线（A/HK/US）+ 分钟（仅A股 1/5/15/30/60m） | A/HK/US 日线全历史（A股含换手率小数/成交额）；A股分钟前置护栏 `1m≤10天 / 5-30m≤60天 / 60m≤180天` | 无需 API Key；严格复权口径匹配、有限 OHLCV 与交易日/时间槽守卫，支持 `security_status.yaml` 上市日与停牌证据 |
| 美股 / 美股 ETF / 全球资产 | `query_yfinance` | 多源路由（美股日线 5 源：新浪/东财/腾讯/Yahoo/Stooq；外盘 `=F`/`=X`/`^`：Yahoo/Stooq；分钟与盘前盘后走 `yfinance`） | 日线 + 分钟（含盘前盘后） | 日线按 `period`（`1d`~`max`）或起止日期；分钟受 Yahoo 免费窗口与前置跨度双重守卫 | 自动识别 `yfinance` 吞掉的 `YFRateLimitError` 并冷却切换；分钟超限零请求抛 `CoverageError`/护栏提示 |
| 世界银行宏观指标 | `query_worldbank` | `wbgapi` | 年频 | 依指标而定（通常 1960 至今） | 需已知指标代码（如 GDP `NY.GDP.MKTP.CD`） |
| arXiv 学术论文 | `query_arxiv` | `arxiv` | 按检索排序 | 全库 | 返回标题、作者、摘要、PDF 链接 |
| 中国境内债券 | `query_bond` | `akshare` / 中国货币网直连 | 日频 / 发行静态 | 国债收益率、交易所行情按区间；`issue_info` 全量检索 | `issue_info` 单次约 **75s**（同会话 10 分钟内复用防抖缓存）；无中债估值 YTM |
| 可转债 | `query_convertible_bond` | `akshare`（一览：东财→同花顺）/ 集思录 | 一览/条款静态 + 日/分钟 K线 + 财务三表 | 日线全历史；分钟受前置护栏与免费源限制 | 城投/非上市发行人财务返回引导提示 |
| 股票名称 → 代码 | `resolve_stock_code` | 多源路由（新浪 suggest → 东财全表） | 实时静态 | — | 支持简称与公司全称；支持省略 `file_path` |
| 国内期货 | `query_futures` | `akshare`（新浪/交易所） | 日线 + 分钟（1/5/15/30/60m）+ 挂牌清单 | 单合约/主连日线全历史（主连 83 品种自 2005-01-04 或上市日，IF0 自 2017-01-17）；分钟约 **4 个交易日** | 严格保留 `date..settle` 8 列契约；分钟具备前置护栏与深度守卫 |
| 国内指数 | `query_index` | 多源路由（沪深日线 7 源 / 分钟 3 源：新浪/东财/腾讯/搜狐/Yahoo/Stooq/Baostock；中证：中证官网→东财） | 日线 + 分钟（仅沪深） | 沪深日线 2014 起、分钟受时间槽与前置护栏校验；中证 `930/950` 系列日线全历史 | 中证官网源慢约 **10s** 且无分钟 |
| A股场内 ETF | `query_etf` | 多源路由（日线 5 源：新浪/东财/腾讯/Yahoo/Stooq；分钟 3 源：新浪/东财/腾讯） | 日线 + 分钟 | 日线约 2012 起；分钟受时间槽与前置护栏校验 | 日线**无复权**（原始价） |
| 国内期权 | `query_options` | `akshare`（新浪/上交所/CFFEX） | 仅日线 + 月份/合约清单 | 合约挂牌期内日线 | 先查月份/合约再查日线；`file_path` 可省略 |
| 美股期权 | `query_us_options` | `yfinance` | 到期日清单 / 单到期日期权链（calls/puts） | 当前在市合约 | 先 `kind=expiries` 再 `kind=chain` |
| 全球利率与波动率 | `query_global_rates` | 东财/新浪/纽约联储/CBOE/Yahoo/Stooq | 日频 | 美债长端 1990 起、短端近 1000 交易日；EFFR 2000-07 起；VIX 1990 起 | 免 API Key；美元指数 3 源（东财→Yahoo→Stooq），VIX 2 源（CBOE→Yahoo） |
| 汇率 | `query_fx` | 外汇局/新浪/Yahoo/Stooq | 日频 / 牌价分页 | 央行中间价 1994 起（25 币种）；中行牌价约 2012 起 | `mid` 单位为 **100 外币 = X 人民币**；离岸/交叉盘 2 源（Yahoo→Stooq） |
| 商品现货 | `query_spot` | `akshare`（上金所/生意社） | 日频 | 上金所 2016-12 起（约 10 年）；生意社按区间 | `sy` 含基差，单次区间最长 **1 年**且逐日抓取较慢 |
| 多序列对齐合并 | `align_series` | 本地 `pandas` | 日频 / 周重采样 / 月重采样 | 取决于输入 CSV | 纯本地计算不联网；周/月取期末最后一个实际交易日 |
| 交易规则参数表 | `query_trading_rules` | 包内静态 YAML | 按 `as_of` 生效区间 | 覆盖历史调档至现行规则（157 行） | 纯本地不联网；`commodity_futures` 返回引导行；`file_path` 可省略 |

---

## 金融输入归一化

用户给金融标的时可能贴代码、简称、全称或发行人名。本服务支持先把输入归一化为统一代码再查询：

- **股票**：公司简称/全称 → `resolve_stock_code` → 代码候选 → `query_stock`（新浪 suggest API 支持全称反查）
- **标债**：发行人名 → `query_bond(kind=issue_info, bond_issue=...)` → 最新一只债代码 → 继续查基本信息/财务
- **可转债**：正股简称 → `query_convertible_bond(kind=overview, keyword=...)` → 该公司转债
- **发行人财务**：任意债代码/发行人名 → 先归一化到代码 → `query_convertible_bond(kind=issuer_finance, ...)`
- **期货**：直接给合约/主连代码（`IM2612`/`IM0`/`IM主连` 自动归一）；查挂牌合约用 `query_futures(kind=contracts, symbol=品种如IM)`（合约清单走交易所官方挂牌表，DCE/GFEX 品种忽略 `trade_date`，返回当前挂牌）
- **指数**：`000852`/`sh000300` 自动补交易所前缀走新浪；中证系列 `930xxx/950xxx` 自动走中证官网源（慢约 10 秒，无分钟）
- **ETF**：`510300` 按首位自动补 `sh`/`sz` 前缀
- **期权（境内）**：先 `query_options(kind=months/contracts, underlying=...)` 拿到期月份/合约代码，再 `kind=hist` 查日线；合约代码宽容格式（`IO2706-P-5600` 与 `io2706p5600` 等价）
- **美股期权**：先 `query_us_options(kind=expiries, symbol=...)` 获取到期日，再 `query_us_options(kind=chain, symbol=..., expiry=..., option_type=all|call|put)` 查期权链
- **美股分钟线 / 外盘期货与指数**：`query_yfinance` 传 `interval`（`1m/5m/15m/30m/60m/1h`）、`prepost=true` 或外盘代码（`^` 前缀、`=F`/`=X` 后缀）时自动路由至 Yahoo Finance

城投/非上市发行人无上市股票，`resolve_stock_code` 返回空候选；其债券的 `issuer_finance` 返回引导性提示（免费层无财务，建议查 Wind/企业预警通）。

---

## 架构

```
Agent（Claude Code / Codex / Cursor / OpenCode 等）
        ↓ MCP stdio
local-datasource（本仓库）
        ↓ 统一路由 & 口径守卫
SourceRouter（厂商级熔断/退避/在途限流） + Canonical Schema（直接/转换映射 + OHLCV/覆盖守卫）
        ↓ 多源并行备选
akshare / yfinance / baostock（懒加载） / wbgapi / arxiv / requests（腾讯/搜狐/Stooq HTTP 直连）
        ↓ 原始数据源
新浪 / 腾讯 / 东财 / 搜狐 / 证券宝 / 交易所官网 / 中证指数 / 同花顺 / 外汇局 / 上金所 / 生意社 / 纽约联储 / CBOE / Yahoo Finance / Stooq / World Bank / arxiv.org
```

---

## 多源路由、口径大表与数据质量守卫

为避免单一免费上游触发限流、境内外 IP 拦截或静默返回残缺行情，本仓库内置三层保护机制（零配置开箱可用）：

1. **厂商级共享熔断与故障切换（`providers/router.py`）**：
   - 采用主流的 **Priority Failover + Vendor-Level Circuit Breaker**：优先复用健康主源以保持数据口径连续；任一厂商发生网络超时、限流（429/403）、列漂移或价格冲突时进入指数退避冷却（默认 `180s → 600s → 1800s`），同会话内全仓工具自动跳过该厂商。
   - 精细区分五类错误：业务参数错（不切不冷）、单标无数据（切源不冷）、单源覆盖不足 `CoverageError`（切源不冷，全源不足时上抛）、本地在途配额满 `LocalQuotaFullError`（切源不冷健康厂商）、上游硬故障/限流 `UpstreamRateLimitError`/`SchemaDriftError`（切源并冷却）；全源冷却时按 Half-Open 节流探测自愈。
2. **内部数据集口径大表与双映射（`providers/schema.py`）**：
   - 外部各渠道统一映射到内部标准表结构，通过**直接映射**与**转换映射**统一单位（东财/腾讯成交量手→股、换手率百分比→小数）与复权口径（严禁把原价当复权或把复权当原价返回）。
3. **日线/分钟线质量与覆盖守卫（`providers/common.py`）**：
   - **高频前置护栏**：发请求前拦截超长分钟跨度（`1m ≤ 10 天`、`5/15/30m ≤ 60 天`、`60m/1h ≤ 180 天`），零消耗额度并给出日线/重采样建议。
   - **A 股分钟时间槽与 OHLCV 守卫**：按 `Asia/Shanghai` 北京时间与粒度校验应有交易时间槽（支持 `1/5/15/30/60m` 与盘前/盘中判定），剔除未来 bar、去重精确重复行、拒收同槽 OHLCV 冲突与无效/非有限数值（`--`/`NaN`/`inf`）。
   - **沪深 A 股日线覆盖与个券状态证据**：在 `expected_days` 校验前强制执行有限 OHLCV 与同日去重/冲突校验；结合包内可信交易所公告快照 `assets/security_status.yaml`（支持 `LOCAL_DATASOURCE_SECURITY_STATUS_FILE` 与 `config.yaml` 的 `routing.security_status_file` 扩展更新）剔除上市前与可信全日停牌脏行，并按日期严格区分“已确认应有交易缺失”与“个券交易状态未核实”。

---

## 文件结构

```
.
├── SKILL.md                        # Agent 执行手册
├── README.md                       # 项目介绍（本文档）
├── CHANGELOG.md                    # 里程碑变更记录
├── pyproject.toml                  # Python 包配置与依赖（含主版本上界）
├── uv.lock                         # uv 依赖锁文件（uv sync --locked 复现环境）
├── config.yaml                     # 可选配置文件
├── src/local_datasource/           # MCP server 源码
│   ├── server.py                   # 服务入口：注册 tools、处理调用
│   ├── cli.py                      # download 批量下载子命令（唯一写缓存的入口）
│   ├── cache.py                    # 下载缓存纯函数：key/路径/manifest/新鲜度
│   ├── config.py                   # 加载 config.yaml / 环境变量
│   ├── formatters.py               # 统一 CSV 输出与预览
│   ├── assets/
│   │   ├── trading_rules.yaml      # 交易规则参数静态表（附录 B 调研，随包分发）
│   │   ├── security_status.yaml    # 沪深 A 股个券上市日与停复牌公告可信快照（随包分发）
│   │   └── listing_dates.yaml      # 兼容旧版上市日元数据
│   └── providers/                  # 各数据源适配器与核心路由层
│       ├── router.py               # 多源优先级路由、厂商级熔断退避、在途限流与会话区域微调
│       ├── schema.py               # 内部口径大表、直接/转换映射、跨源代码转换与高频前置护栏
│       ├── sources.py              # 独立免 Key 适配器：腾讯 HTTP、搜狐 HTTP、Stooq CSV、懒加载 Baostock
│       ├── common.py               # 共享工具：日期过滤、日线/分钟覆盖与 OHLCV 质量守卫、Yahoo 限流捕获
│       ├── stock.py                # A/HK/US 股票（日线/A股分钟）+ resolve_stock_code 名称反查
│       ├── yahoo.py                # 美股/全球资产
│       ├── worldbank.py            # 世界银行
│       ├── arxiv.py                # arXiv 论文
│       ├── bond.py                 # 中国境内债券（国债收益率/信用债发行/交易所行情）
│       ├── convertible_bond.py     # 可转债（一览/条款/历史K线/发行人财务）
│       ├── futures.py              # 国内期货（行情/合约清单）
│       ├── index.py                # 国内指数（沪深/中证系列）
│       ├── etf.py                  # A股场内 ETF
│       ├── options.py              # 期权（ETF/股指：月份/清单/日线）
│       ├── us_options.py           # 美股期权（到期日清单/期权链）
│       ├── global_rates.py         # 全球利率（美债收益率/美联储 EFFR/美元指数/VIX）
│       ├── fx.py                   # 外汇（中间价/中行牌价/离岸 USDCNH/交叉盘）
│       ├── spot.py                 # 现货（上金所贵金属/生意社大宗含基差）
│       ├── align.py                # 多序列对齐合并（宽表/重采样，纯本地）
│       └── rules.py                # 交易规则参数表（按 as_of 取生效值，纯本地）
├── samples/                        # 产物样板包（生图/制表/HTML 看板脚本与输出）
│   ├── README.md
│   ├── generate_samples.py
│   └── outputs/                    # 统一存放 CSV/PNG/HTML 样板产物
└── tests/                          # 离线单测、契约回归与联网冒烟测试
```

---

## 依赖

- Python >= 3.11.5
- `mcp`：MCP 服务器框架
- `akshare`：A股/港股/美股/ETF/债券/可转债 行情
- `yfinance`：美股/外盘分钟线、盘前盘后、外盘期货/指数/外汇及美股期权链接口（兼境外日线备选源）
- `baostock`：A 股日线与 5/15/30/60 分钟线免注册懒加载兜底源
- `wbgapi`：世界银行数据
- `arxiv`：arXiv 论文搜索
- `pandas`：数据处理
- `pyyaml`：配置文件与元数据快照解析
- `requests`：新浪 suggest、腾讯/搜狐/Stooq 公共免 Key 接口直连

可选：
- `matplotlib`：运行 `samples/generate_samples.py` 绘图

---

## 安装

```bash
# 方式 A（推荐）：按 uv.lock 复现锁定环境
uv sync --locked

# 方式 B：标准 pip 可编辑安装
pip install -e .
```

安装完成后，`local-datasource` 命令会被加入 PATH。

---

## 启动 MCP 服务

```bash
local-datasource
```

服务通过标准输入输出（stdio）与 Agent 通信。可以用以下命令快速验证是否启动成功：

```bash
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"test","version":"1.0"}}}' | local-datasource
```

若返回初始化结果，说明服务正常。

---

## 批量下载（download 命令）

除了作为 MCP 服务被 Agent 调用，本库还提供一个**批量下载子命令**，把常用数据在本地预取成 CSV 缓存，供回测、研究复用：

```bash
local-datasource download --config FILE [--data-dir DIR] [--force]
```

- `--config`（必填）：清单 YAML 路径
- `--data-dir`：缓存根目录；优先级 **CLI `--data-dir` > 清单顶层 `data_dir` > `config.yaml` 的 `cache.data_dir`**
- `--force`：忽略"当天已拉取"的新鲜度判断，强制重新下载

清单 YAML 格式（`assets` 列表，每条 `{tool, args, start_date?, end_date?}`）：

```yaml
# batch.yaml
data_dir: ./datasource-cache   # 顶层可选；CLI --data-dir 优先
assets:
  - tool: query_global_rates
    args: {kind: us_treasury, tenure: all}
  - tool: query_stock
    args: {ticker: "600519", market: a, adjust: qfq, period: daily}
    start_date: "2025-01-01"   # 可选：合并进 args；与 args 内同名值同时存在时,这里优先
    end_date: "2025-12-31"
  - tool: query_fx
    args: {kind: mid, currency: usd,eur}
```

支持的 `tool` 白名单为 13 个查询工具（`query_stock`/`query_yfinance`/`query_worldbank`/`query_arxiv`/`query_bond`/`query_convertible_bond`/`query_futures`/`query_index`/`query_etf`/`query_options`/`query_global_rates`/`query_fx`/`query_spot`）。`resolve_stock_code`（名称反查）、`align_series`（本地对齐）、`query_trading_rules`（M4 静态规则表）**不支持**出现在清单中——它们不产出待缓存的行情序列。未知 tool 名、缺 `args` 会在启动时一次性报错并列出合法 tool 名，校验全部通过后才开始下载。

每条目输出一行状态：

- `SKIP <tool>/<key>`：当天已拉取过（manifest 的 `last_fetched` 为今天）且未 `--force`，直接复用缓存
- `FETCH <tool>/<key> <rows> rows`：调用 provider 下载并写入缓存
- `FAIL <tool>/<key> <error>`：该条目失败；**单条失败不中断整批**，全部条目跑完后只要存在失败，退出码为 `1`（全部成功 `0`，清单/用法错误 `2`）

缓存目录布局：每条目落在 `<data_dir>/<tool>/<key>.csv`，旁边有同名的 `<key>.manifest.json` 元信息（含 args、行数、首末日期、`last_fetched`）。`key` 由工具名与参数生成，可读且末尾带 8 位哈希，例如：

```
datasource-cache/
└── query_global_rates/
    ├── query_global_rates-kind-us_treasury-tenure-all-1a2b3c4d.csv
    └── query_global_rates-kind-us_treasury-tenure-all-1a2b3c4d.manifest.json
```

> **架构说明**：MCP 查询路径**不做任何缓存**，永远直连数据源；`download` 是唯一写缓存的入口。缓存仅供用户显式预取/复用，不会让 Agent 拿到过期数据。

---

## 配置说明

### 1. MCP 服务配置（Claude Code / Codex / Cursor / OpenCode）

在对应客户端的 MCP 配置文件（如 `claude_mcp_settings.json`、`.codex/config.json`）中添加：

```json
{
  "mcpServers": {
    "local-datasource": {
      "command": "local-datasource",
      "env": {
        "LOCAL_DATASOURCE_CONFIG": "/path/to/local-datasource/config.yaml"
      }
    }
  }
}
```

> 若客户端启动时未继承虚拟环境 `PATH`，可将 `"command"` 改为 `python`（或虚拟环境内的 Python 绝对路径），并加 `"args": ["-m", "local_datasource.server"]`。建议在 `env` 中绑定 `LOCAL_DATASOURCE_CONFIG`，避免因客户端工作目录不在仓库根目录而找不到 `config.yaml`。

### 2. Skill 接入（激活自然语言参数映射）

将仓库根目录的 `SKILL.md` 放入你的 Agent 的 Skills 目录（例如 `~/.claude/skills/local-datasource/SKILL.md` 或对应工具的 skill 路径）。接入后，Agent 会自动按照手册把你的自然语言（公司全称、相对时间、复权口径、对齐绘图需求）准确转换为 MCP 工具参数。

### 3. `config.yaml` 配置项与查找顺序

服务启动时按以下优先级查找配置文件（找不到则回退内置默认值）：
1. 当前工作目录下的 `./config.yaml`
2. 环境变量 `LOCAL_DATASOURCE_CONFIG` 指定的路径
3. 用户配置目录 `~/.config/local-datasource/config.yaml`

```yaml
providers:
  yahoo:
    # 默认使用 akshare（免 key）。设为 true 则默认使用 yfinance。
    use_yfinance: false

# 轻量查询（未显式传入 file_path 时）的默认输出目录，默认 ./output
# output:
#   default_dir: ./output

# 下载缓存目录（仅 download CLI 使用；MCP 查询工具不读写缓存）。
# cache:
#   data_dir: ./datasource-cache

# 可选：多源路由与熔断参数（零配置即可使用内置默认值）。
# routing:
#   disabled_sources: []             # 按需禁用指定上游厂商，如 [eastmoney]
#   cooldown_steps: [180, 600, 1800] # 连续硬故障冷却阶梯（秒）
#   timeout_seconds: 15.0            # 单次上游请求超时保护（秒）
#   security_status_file: null       # 自定义个券上市日/停复牌公告快照 YAML 路径（优先级低于 LOCAL_DATASOURCE_SECURITY_STATUS_FILE）
```

---

## 自然语言提示词用例与产物样板

你不需要手写 JSON 参数——只要接入了本 MCP 服务与 `SKILL.md`，就可以直接用自然语言向 Agent 下达指令，既可以只提取原始 CSV，也可以要求进一步加工成**统计摘要表、对比图或交互式 HTML 看板**。

### 前置参数对照表：自然语言如何传参

#### 1. 通用参数（多数资产共享）

| 参数维度 | 自然语言常见表达示例 | 映射到的底层参数 | 说明 |
|---|---|---|---|
| **标的 / 代码** | 「贵州茅台酒股份有限公司」「600519」「IM主连」「成都东方广益」 | `ticker` / `symbol` / `keyword` / `bond_issue` | 名称会自动先归一化为代码 |
| **时间范围** | 「去年以来」「2025-01-01 到今天」「最近 3 个交易日」 | `start_date` / `end_date`（或 `period`） | Agent 会自动换算为 `YYYY-MM-DD` |
| **频率 / 粒度** | 「日线」「5分钟线」「周频重采样」 | `period`（`daily`/`min`）、`freq`（`1/5/15/30/60`）、`resample` | 分钟线注意 4~8 交易日覆盖上限 |
| **保存路径** | 「保存到 `data/moutai.csv`」（或不指定） | `file_path` | 轻量查询可完全省略；其余由 Agent 自动命名落盘 |

#### 2. 资产特有参数（按品类区分）

| 资产 / 工具 | 特有参数维度 | 自然语言常见表达示例 | 映射参数与取值 |
|---|---|---|---|
| **股票** (`query_stock`) | 复权方式 | 「前复权」「后复权」「不复权/原始价」 | `adjust`: `qfq`（默认）/ `hfq` / `none` |
| **美债** (`query_global_rates`) | 期限 | 「10年期美债」「全部关键期限」 | `kind="us_treasury"`, `tenure`: `10y` / `all` / `2y` / `3m` 等 |
| **信用债** (`query_bond`) | 查法二选一 | 「查 `2180495.IB`」vs「查成都东方广益最新一只债」 | `bond_code` 与 `bond_issue` 互斥 |
| **可转债** (`query_convertible_bond`) | 视图与报表 | 「强赎回售条款」「正股利润表」 | `kind`: `overview`/`terms`/`history`/`issuer_finance`, `report_type` |
| **汇率** (`query_fx`) | 牌价口径与币种 | 「央行美元中间价」「中行港币牌价」「离岸人民币」 | `kind`: `mid`(`currency`) / `bochina`(`symbol`) / `usdcnh` / `cross`(`pair`) |
| **现货** (`query_spot`) | 品种与基差 | 「上金所 Au99.99」「生意社铜(CU)现货和基差」 | `kind`: `sge`(`symbol`) / `sy`(`symbols` + 起止日期) |
| **对齐合并** (`align_series`) | 拼接与填充 | 「取交集」「外连接并前向填充」「按周对齐」 | `align`: `inner`/`outer`, `fill`: `ffill`/`none`, `resample`: `week`/`month` |
| **交易规则** (`query_trading_rules`) | 历史生效时点 | 「2021年6月1日 A股印花税」 | `market="a"`, `as_of="2021-06-01"`, `parameter="印花税"` |

---

### 多维度自然语言提示词实例（可直接复制替换）

| 维度 | 提示词实例（直接发给 Agent） | 触发链路与参数映射 | 产出物 |
|---|---|---|---|
| **1. 名称反查 + 单资产取数** | 「帮我查一下**贵州茅台酒股份有限公司**从 **2025-06-01 到 2026-06-01** 的**后复权**日线行情，保存到 `output/moutai_hfq.csv`。」 | `resolve_stock_code(keyword="贵州茅台酒股份有限公司")` → `query_stock(ticker="600519", market="a", adjust="hfq", ...)` | 结构化行情 CSV（含换手率、成交额） |
| **2. 高频分钟线** | 「导出 **510300（沪深300ETF）**最近 **3 个交易日**的 **5 分钟线**。」 | `query_etf(symbol="510300", period="min", freq="5", start_date=..., end_date=...)` | 分钟 K 线 CSV |
| **3. 宏观利率与信用债** | 「拉取 **10 年期美债收益率**近 5 年数据；顺便查一下**成都东方广益**最近发行的一只信用债信息。」 | `query_global_rates(kind="us_treasury", tenure="10y", ...)` + `query_bond(kind="issue_info", bond_issue="成都东方广益")` | 美债利率 CSV + 最新债券信息 CSV |
| **4. 多资产对齐 + 制表 + 出图** | 「拉取**紫金矿业、腾讯控股、AAPL、黄金ETF(GLD)** 近一年日线，**按周对齐合并**成宽表（缺失值前向填充），计算各资产**区间收益率、年化波动率和最大回撤**汇总表，并以首日=100画一张**归一化走势对比图**。」 | 4 次行情查询 → `align_series(resample="week", align="outer", fill="ffill")` → pandas 统计 + matplotlib 绘图 | `aligned_assets.csv`、`performance_summary.csv`、`normalized_comparison.png` |
| **5. 现货基差分析出图** | 「获取**铜(CU)** 最近 3 个月的现货价格、主力合约价格与基差率，并画一张**期现价格与基差率双联图**。」 | `query_spot(kind="sy", symbols=["CU"], start_date=..., end_date=...)` → matplotlib 双联图 | `spot_cu_basis.csv`、`spot_basis_chart.png` |
| **6. HTML 交互看板** | 「基于上面紫金矿业、腾讯、AAPL、GLD 的周频对齐数据，生成一份**单文件 HTML 交互看板**，包含 KPI 卡片、可点击图例切换的走势图和绩效表。」 | 复用对齐宽表与统计结果 → 生成自包含 HTML | `market_dashboard.html` |
| **7. 历史时点规则查询** | 「查一下 **2021 年 6 月 1 日**那天 **A 股印花税**的生效标准和来源。」 | `query_trading_rules(market="a", as_of="2021-06-01", parameter="印花税")` | 含生效区间、官方来源与置信度的 CSV（摘要直接完整展示） |

---

### 产物样板包与图例预览（`samples/`）

仓库内置 [`samples/generate_samples.py`](samples/generate_samples.py)，可一键复现上述第 4~6 维度的全部产物至 [`samples/outputs/`](samples/outputs/)：

```bash
python samples/generate_samples.py          # 离线生成样板数据（稳定可复现）
python samples/generate_samples.py --live   # 联网拉取最新数据重新生成
```

- **表类产物**：[`aligned_assets.csv`](samples/outputs/aligned_assets.csv)（周频对齐宽表）、[`performance_summary.csv`](samples/outputs/performance_summary.csv)（收益率/波动率/最大回撤汇总表）、[`spot_cu_basis.csv`](samples/outputs/spot_cu_basis.csv)（铜现货与基差数据）
- **HTML 交互看板**：[`samples/outputs/market_dashboard.html`](samples/outputs/market_dashboard.html)（浏览器直接打开，支持 KPI 卡片与图例交互切换）
- **图例预览**：

![多资产周频归一化走势对比图](samples/outputs/normalized_comparison.png)

![铜现货与主力合约价格及基差率双联图](samples/outputs/spot_basis_chart.png)

---

## 调用数据案例（底层 JSON 参数参考）

### 查询 A 股：贵州茅台

```json
{
  "ticker": "600519",
  "market": "a",
  "start_date": "2025-06-01",
  "end_date": "2026-06-24",
  "file_path": "/tmp/moutai.csv"
}
```

Tool：`query_stock`

### 查询港股：腾讯

```json
{
  "ticker": "00700",
  "market": "hk",
  "start_date": "2025-06-01",
  "end_date": "2026-06-24",
  "file_path": "/tmp/tencent.csv"
}
```

Tool：`query_stock`

### 查询美股/ETF：黄金 GLD

```json
{
  "ticker": "GLD",
  "period": "1y",
  "file_path": "/tmp/gld.csv"
}
```

Tool：`query_yfinance`

默认使用 `akshare` 的美股日线接口；若需要 Yahoo Finance 数据，添加 `"use_yfinance": true`：

```json
{
  "ticker": "AAPL",
  "period": "1y",
  "use_yfinance": true,
  "file_path": "/tmp/aapl_yahoo.csv"
}
```

查询分钟线或盘前盘后时无需显式 `use_yfinance`（自动路由到 Yahoo Finance）：

```json
{
  "ticker": "AAPL",
  "interval": "5m",
  "start_date": "2026-12-01",
  "end_date": "2026-12-05",
  "prepost": true,
  "file_path": "/tmp/aapl_5m.csv"
}
```

外盘期货/外汇/指数代码（`GC=F`/`EURUSD=X`/`^GSPC`）同样自动走 yfinance。分钟线免费深度有限（1m 约 7 天、5/15/30m 约 60 天、60m 约 730 天），超出覆盖会报错并给补数指引。

### 查询世界银行：中国 GDP 现价

```json
{
  "indicator": "NY.GDP.MKTP.CD",
  "country": "CHN",
  "start_year": 2020,
  "end_year": 2023,
  "file_path": "/tmp/china_gdp.csv"
}
```

Tool：`query_worldbank`

### 搜索 arXiv 论文

```json
{
  "query": "large language model retrieval augmented generation",
  "max_results": 10,
  "sort_by": "relevance",
  "file_path": "/tmp/llm_rag.csv"
}
```

Tool：`query_arxiv`

### 查询国债收益率曲线

```json
{
  "kind": "yield_curve",
  "start_date": "2025-01-01",
  "end_date": "2025-06-30",
  "file_path": "/tmp/bond_yield.csv"
}
```

Tool：`query_bond`（kind=`yield_curve`）

### 查询信用债发行信息

```json
{
  "kind": "issue_info",
  "bond_code": "2180495.IB",
  "file_path": "/tmp/bond_issue.csv"
}
```

Tool：`query_bond`（kind=`issue_info`，`bond_code` 精确匹配单只，支持 `2180495.IB` / `2180495` 格式，避免子串误命中）

### 按发行人查最新一只债

```json
{
  "kind": "issue_info",
  "bond_issue": "成都东方广益",
  "file_path": "/tmp/bond_by_issuer.csv"
}
```

Tool：`query_bond`（kind=`issue_info`，`bond_issue` 按发行人查，返回发行日期最新的一只债代码；与 `bond_code` 互斥）

### 查询可转债一览

```json
{
  "kind": "overview",
  "file_path": "/tmp/cb_overview.csv"
}
```

Tool：`query_convertible_bond`（kind=`overview`，返回全市场转债含转股溢价率/评级/规模，可选 `keyword` 按简称过滤）

### 查询发行人财务报表

```json
{
  "kind": "issuer_finance",
  "stock_code": "sh603938",
  "report_type": "资产负债表",
  "file_path": "/tmp/issuer_finance.csv"
}
```

Tool：`query_convertible_bond`（kind=`issuer_finance`，`bond_code`/`stock_code` 二选一；城投/非上市发行人返回引导性提示而非报错）

### 股票名称反查代码

```json
{
  "keyword": "贵州茅台酒股份有限公司",
  "file_path": "/tmp/resolve_stock.csv"
}
```

Tool：`resolve_stock_code`（首选新浪 suggest API，简称精确命中、全称从关联字段提取代码；城投/非上市发行人返回空候选；多候选时择一再调 `query_stock`）

### 查询期货：IM 主连日线

```json
{
  "symbol": "IM0",
  "period": "daily",
  "start_date": "2026-06-01",
  "end_date": "2026-08-28",
  "file_path": "/tmp/im_main.csv"
}
```

Tool：`query_futures`（单合约改 `symbol: IM2612` 得全历史；分钟加 `period: min`，深度约 4 个交易日，超覆盖报错并给补数指引）

### 查询指数：中证1000 日线

```json
{
  "symbol": "000852",
  "period": "daily",
  "start_date": "2014-10-17",
  "end_date": "2026-08-28",
  "file_path": "/tmp/csi1000.csv"
}
```

Tool：`query_index`（中证系列 `930xxx` 走中证官网源，慢约 10 秒、无分钟数据）

### 查询 ETF：沪深300ETF 分钟

```json
{
  "symbol": "510300",
  "period": "min",
  "freq": "1",
  "start_date": "2026-08-25",
  "end_date": "2026-08-27",
  "file_path": "/tmp/etf_min.csv"
}
```

Tool：`query_etf`（日线去 `period/freq` 加日期区间；日线源无复权）

### 查询期权：IO 到期月份 → 单合约日线

```json
{
  "kind": "months",
  "underlying": "IO",
  "file_path": "/tmp/io_months.csv"
}
```

Tool：`query_options`（合约清单 `kind: contracts`；日线 `kind: hist, symbol: "IO2706-P-5600"`）

### 查询美股期权：AAPL 到期日 → 期权链

```json
{
  "symbol": "AAPL",
  "kind": "expiries",
  "file_path": "/tmp/aapl_expiries.csv"
}
```

```json
{
  "symbol": "AAPL",
  "kind": "chain",
  "expiry": "2026-12-18",
  "option_type": "call",
  "file_path": "/tmp/aapl_chain.csv"
}
```

Tool：`query_us_options`（先 `kind: expiries` 拿到期日，再 `kind: chain` 查 calls/puts；`option_type` 可选 `all`/`call`/`put`）

### 查询美债收益率

```json
{
  "kind": "us_treasury",
  "tenure": "all",
  "file_path": "/tmp/us_treasury.csv"
}
```

Tool：`query_global_rates`（kind=`us_treasury`，`tenure: all` 返回 2/5/10/30 年及 10Y-2Y 利差，1990 年起；短端期限如 `3m` 仅近 1000 交易日；kind=`fed_rate`/`dxy`/`vix` 分别查美联储 EFFR、美元指数（东财失败自动回退 Yahoo）、VIX（CBOE 直连，1990 起））

### 查询汇率中间价

```json
{
  "kind": "mid",
  "currency": "usd,eur",
  "file_path": "/tmp/fx_mid.csv"
}
```

Tool：`query_fx`（kind=`mid` 外汇局官方中间价，1994 年起，单位为 100 外币 = X 人民币；kind=`bochina` 中行牌价需 `symbol` 如"美元"且起止日期必填；kind=`usdcnh`/`cross` 走 Yahoo，不可达时明确报错）

### 查询现货黄金：上金所 Au99.99

```json
{
  "kind": "sge",
  "symbol": "Au99.99",
  "file_path": "/tmp/au9999.csv"
}
```

Tool：`query_spot`（kind=`sge` 上金所贵金属日线，2016-12 起约 10 年深度；kind=`sy` 生意社大宗现货含主力合约价与基差，需 `symbols: ["CU","RB"]` 且起止日期必填、单次区间最长 1 年）

### 对齐合并多份行情 CSV 为宽表

```json
{
  "file_paths": ["/tmp/moutai.csv", "/tmp/gld.csv"],
  "columns": ["close", "close"],
  "names": ["moutai", "gld"],
  "align": "outer",
  "fill": "ffill",
  "file_path": "/tmp/merged.csv"
}
```

Tool：`align_series`（纯本地合并不联网；`columns`/`names` 与 `file_paths` 一一对应，缺省各取 `close`、列名用文件名；`resample: "week"/"month"` 重采样时每期取最后一个实际交易日）

### 查询交易规则参数：A 股某历史日期的印花税

```json
{
  "market": "a",
  "as_of": "2021-06-01",
  "file_path": "/tmp/rules_a.csv"
}
```

Tool：`query_trading_rules`（纯本地读包内静态表；不传 `as_of` 取现行值；`market: "commodity_futures"` 返回查交易所当日结算参数的引导性提示而非报错；输出含生效区间/来源/置信度等 12 个字段，可选 `parameter: "印花税"` 子串过滤）

---

## 扩展新数据源

`src/local_datasource/providers/` 下的每个文件都是一个独立适配器，新增数据源的步骤：

1. 在 `providers/` 新增一个 Python 文件，实现 `query_xxx(...)` 函数，返回 `tuple[str, str]`（文件路径 + 预览文本）。
2. 在 `server.py` 新增一个 `@mcp.tool(structured_output=False)` 薄工具函数：参数注解（`Annotated`/`Literal`/`Field`）即客户端可见 schema，docstring 即工具描述；函数体一行转发 `_safe_summary`。
3. 在 `_summary_for()` 中增加对应路由分支。
4. 更新 `SKILL.md` 和 `README.md` 的 tool 说明。

---

## 测试

测试随仓库分发（`tests/` 目录）。离线单测不连网；联网冒烟默认开启，设 `SKIP_INTEGRATION=1` 跳过：

```bash
python -m pytest tests/ -v              # 全量(含联网冒烟)
SKIP_INTEGRATION=1 python -m pytest tests/ -q   # 仅离线
```

包含配置加载、格式化、缓存与 CLI、16 个 provider 的测试、MCP server 工具注册（17 个 tool）。

---

## 网络环境已知风险

以下为在本机实测（2026-09）确认的数据源网络情况，也是本轮海外数据源选型的依据（CBOE、纽约联储直连可达）：

- **东财非 A 股端点部分网络被拒**：东财的全球指数/期货 K 线等非 A 股端点在部分网络环境下不可达（A 股相关端点不受影响）。美元指数已内置 Yahoo 自动回退。
- **金十美联储决议源 2025-09 起停更**：美联储利率已改用纽约联储官方 EFFR API（免 key 直连）。
- **FRED / treasury.gov / stooq 在本机实测不可用**：美债收益率走东财全表（1990 起，短端走新浪），VIX 走 CBOE 官方 CSV 直连，不依赖上述源。

---

## 注意事项

- **分钟数据深度有限**（免费源天花板）：期货分钟约 4 个交易日，腾讯源（个股/指数/ETF）约 8 个交易日。请求区间超出覆盖时会**明确报错并提示从 Wind/终端导出 Excel 补数**，不会静默返回残缺数据。
- **慢源与已知限制**：中证系列指数日线走中证官网（约 10 秒，无分钟）；ETF 日线无复权（原始价）；期权仅日线。期货主连日线为全历史：自品种上市日（或 2005-01-04，取较早）至今，共 83 个主连品种（IF0 特例仅自 2017-01-17 起）。
- **`query_bond(kind=issue_info)` 走中国货币网直连**（akshare 未适配其改版）：站点按 IP 限窗口内请求数，单次查询约 75 秒（30 个债券类型节流遍历）；触发限流（HTTP 421）时自动退避 4 分钟重试一次，仍限流则如实报错。同一发行人的重复查询建议走 `download` 缓存。
- `yfinance` 容易被 Yahoo Finance 限流，因此默认优先使用 `akshare`。
- `akshare` 的接口可能随时间变化，建议定期更新到较新版本。
- World Bank 和 arXiv 通常稳定且无需 API key。

---

## 与 kimi-datasource 的异同

| 维度 | local-datasource | kimi-datasource |
|---|---|---|
| 运行位置 | 本机 | Kimi Code 云端 |
| 登录/账号 | 不需要 | 需要 Kimi Code 账号 |
| 费用 | 免费（受公开接口限额影响） | 消耗 Kimi Code 额度 |
| 数据源 | A/HK/US 股票、境内债券/可转债、期货、指数、A股 ETF、期权、美股/全球资产、全球利率与波动率（美债/EFFR/美元指数/VIX）、汇率、商品现货（贵金属/大宗含基差）、交易规则参数表、多序列对齐合并、World Bank、arXiv | 更多，包括天眼查、Google Scholar、元典法律等 |
| 数据链路 | Agent → 本地 Server → 公开接口 | Agent → Kimi 云服务 → 后端数据源 |
| 可定制性 | 源码本地可见，可修改/扩展 | 黑盒，只能使用官方暴露的 tool |
| 跨 Agent 复用 | 标准 MCP Server，可被多家 Agent 复用 | 仅限 Kimi Code 内部 |

本项目的设计思路是：把常见的免费/公开数据查询能力做成一个本地、透明、可扩展的 MCP 服务。它并不复制 kimi-datasource 的具体实现（其接口实现并不公开），而是基于公开库重新组合出一套可用的本地替代方案。
