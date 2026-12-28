# Changelog

本项目的显著变更记录于此。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/)，条目按功能里程碑组织。

## [2026-12-28] 修复与增强：Issue #9（akshare 双版本兼容、CoverageError 容错、债市/ETF/Baostock 拓展）

### 修复

- **akshare 1.20.x / 1.18.x 双版本兼容层**：新增 `providers/ak_compat.py`（`call_ak` + `_SINA_V8_LOCK`），覆盖全库 ~19 处改名/改参接口；`router.py` 将 `AttributeError`/`ImportError` 归类为 `unsupported`（切源但不冷却厂商）。
- **`CoverageError` 容错与误杀修复**：新增全链路 `allow_partial` 参数及 `routing.allow_partial` 配置（默认 `False` 保持 `quant-chart` 硬契约）；补齐 2027 年上交所/深交所官方休市日历，未核实年份不再抛 `CoverageError` 而是回退工作日并标注 `Warning`；交易日盘后当天尚未落盘（且已有部分数据）时尝试全部备选源后以 `soft_partial` 优雅降级并附 `Warning`；未收录个股（不在 `security_status.yaml`）在默认严格模式下仍拒收，仅显式开启 `allow_partial=True` 时放行并附 `Warning`；修复腾讯日线无日期 640 条误报、前导上市前空段误杀、与 `stock.py` 重复跑守卫、`bj` 遗漏及腾讯分钟写死 320 根。
- **路由器与 Baostock 稳定性**：`router.py` 改用 wall-clock `stale_slot_seconds` 槽位回收（保留 `max_in_flight` 并发上限且杜绝永久死锁）；`baostock` 改由 `baostock_worker.py` 独立子进程执行，超时直接强杀重启重连，且分钟线 >180 天自动切片合并去重。
- **债券 `yield_curve` 与线程安全**：`bond_china_yield` 自动按 ≤300 天切片合并去重；`bond.py` 全局 `_CM_SESSION`/`_CM_CACHE` 加 `_CM_LOCK`。
- **CLI 工具注册**：`cli.py` 的 `TOOL_FUNCS` 补齐 `query_us_options` 与 `query_cn_meta`。

### 新增

- `query_bond(kind="repo")`：回购定盘（`FRR`/`FR`/`FDR` 自动 ≤28 天切片）、银银间 `DR`/`DR001`/`DR007` 快照与历史 `FDR` 提示、银行间 `R` 公报、交易所逆回购（`GC001`/`204001`/`R-001` 等）。
- `query_futures(kind="positions")`：直连中金所官方 GBK CSV 获取 `T/TL/TF/TS/IF/IH/IC/IM` 前 20 机构持仓与净多空汇总（可选 `detail=True` 明细，单次 ≤90 天）。
- `query_etf(kind="nav"|"scale"|"premium")`：ETF 单位/累计净值、每日份额（深市 180 天切片、沪市 ≤60 天）、精确折溢价率。
- `query_cn_meta`（第 18 个 MCP 工具）：A 股复权因子、历史指数成分股（沪深300/中证500/上证50，最新日期可回退中证官网）、证监会行业分类；`query_stock` 支持 `include_adjust_factor` / `adjust_factor_file` 双表落盘。
- 外盘宏观三级容灾与国内备选：`fed_rate` 为 NYFed → FRED EFFR → 东财 FOMC 目标利率（标口径降级 Warning）；`dxy` 增加新浪 `DINIW`（修正 `low`/`high` 列序）；`usdcnh`/`cross` 增加新浪与东财 `fx_hist_em`。
- 默认优先级与护栏校准：A 股日线默认优先腾讯 HTTP；默认分钟上限校准为 `1m≤10d`、`5m≤60d`、`15/30m≤180d`、`60m≤730d`，并在 `query_stock`/`query_etf`/`query_index`/`query_futures` 暴露显式 `source` 参数（`source='baostock'` 支持多年 5/15/30/60m）。

## 2026-09-07
- feat(mcp): 入口层迁移 mcp 2.x（依赖 `mcp>=2.0.0,<3`）——16 个工具改 `MCPServer` 高层 API 注册（签名驱动 schema，工具/参数描述逐字保留）；`_safe_summary` 统一错误包装，`CoverageError` 补数指引保证以文本到达客户端；新增 stdio 探针回归测试；providers/CLI 零改动。已知 schema 渲染差异（spec §4.4）：参数 title 字段、可选参数 anyOf 渲染、use_yfinance 缺省显示 null（实际行为不变）。

## [2026-09-06] 修复：query_bond(issue_info) 直连中国货币网

### 修复

- `query_bond(kind=issue_info)` 按发行人/按代码查恢复可用。断裂根因（2026-09 实测，akshare ≤1.18.94 均未修复）：货币网改版后列表接口 `BondMarketInfoList2` 强制要求 `bondType`，不带时返回错误结构（无 `pageTotal` 键）导致 akshare `KeyError`；其文档指向的查询页已 403 下线
- `providers/bond.py` 新增货币网直连：取类型字典（30 个债券类型）后遍历查询合并，输出列与原 akshare 完全一致（7 个中文列）；输出行为不变——按代码精确过滤、按发行人返回最新一只

### 变更

- 直连适配器尊重站点限流（三出口实证：WAF 按"IP × 窗口请求数"限，阈值个位数请求，pageSize>15 直接 403）：**全串行 + 进程级单连接 keep-alive + 每请求节流 2.5s**；421 时静默退避 4 分钟自动重试一次，仍限流则中止并如实提示；任一类型重试后仍失败则整体报错并列出失败类型，绝不静默返回缺类型的残缺结果
- 实测注意：单次"按发行人查"约 75 秒（30 类型节流遍历）；同一会话内重复查同一发行人建议走 `download` 缓存避免重复触发限流

## [2026-09-06] 回测数据源扩展（三期，11 → 16 tools）

### 新增

- `query_global_rates`：全球利率与波动率——`kind=us_treasury` 美债收益率（2/5/10/30Y 及 10Y-2Y 利差，1990 起；`tenure` 可选期限，短端仅近 1000 交易日）、`kind=fed_rate` 美联储 EFFR 日频（纽约联储官方 API，免 key，2000-07 起）、`kind=dxy` 美元指数（东财失败自动回退 Yahoo）、`kind=vix` VIX 波动率指数（CBOE 官方直连，1990 起）
- `query_fx`：汇率——`kind=mid` 央行官方中间价（1994 起，25 币种，单位为 100 外币）、`kind=bochina` 中行牌价（起止日期必填：akshare 缺省是任取的示例区间，静默透传会拿到错数据）、`kind=usdcnh` 离岸人民币与 `kind=cross` 交叉盘（Yahoo）
- `query_spot`：商品现货——`kind=sge` 上金所贵金属现货日线（2016-12 起约 10 年深度）、`kind=sy` 生意社大宗现货（含现货价/主力合约价/基差；起止日期必填，单次区间最长 1 年）
- `align_series`：多份本库产出的 CSV 按日期对齐合并成宽表（纯本地计算不联网）——并集/交集、前向填充、周/月重采样（每期保留最后一个实际交易日，回测日期真实可成交）
- `query_trading_rules`：交易规则参数表——包内静态 YAML（随包分发，源自附录 B 调研），157 行参数覆盖 spec §3.4 收录的 11 类（印花税全部档位/过户费/经手费与证管费/红利税按持有期/涨跌幅矩阵含 2026-07-06 主板 ST 改 ±10%/T+1 制度与 T+0 白名单/股指期货保证金与平今手续费/国债期货/融资保证金比例含 2026-01-19 回 100%/期权费率/港股通红利税）；`as_of` 按生效区间取当日生效值（缺省今天=现行值），输出含生效区间/来源/置信度等 12 字段，`confidence` 四级（official/media/to_verify/market_estimate），8 条无法复核官方原文的存疑条目保留 `to_verify` 并在 note 写明存疑点；`market=commodity_futures` 返回查交易所当日结算参数的引导性提示而非报错
- `download` 批量下载子命令与本地缓存：清单 YAML 批量预取（每条输出 `SKIP`/`FETCH`/`FAIL` 状态，单条失败不中断整批，`--force` 忽略当天新鲜度强制重拉）；缓存布局 `<data_dir>/<tool>/<key>.csv` + 同名 `.manifest.json`（含 args/行数/首末日期/last_fetched），key 由工具名与参数生成、可读且带 8 位哈希；**MCP 查询路径不做任何缓存，`download` 是唯一写缓存的入口**

### 变更

- 期货主连日线输出列名归一：中文列（日期/开盘价/…/动态结算价）→ 与单合约一致的 8 列 `date,open,high,low,close,volume,hold,settle`（含上游列漂移守卫）；单合约路径列名不变。主连为全历史（自品种上市日或 2005-01-04 取较早，共 83 个主连品种；IF0 特例仅自 2017-01-17 起），quant-chart 消费契约明确排除主连日线，列名变更无存量消费方风险
- 存量文档实测口径修正：删除过时的"主连约 158 日"说法（README/SKILL.md/server.py/futures.py，实测主连日线为全历史）；标注 A 股日线含 `turnover`/`outstanding_share`/`amount`（筹码分布等衍生计算依赖已满足）；新增"网络环境已知风险"小节（东财非 A 股端点部分网络被拒、金十美联储决议源 2025-09 起停更已改用纽约联储 EFFR、FRED/treasury.gov/stooq 本机实测不可达——本轮海外源选 CBOE/纽约联储直连可达即基于此）；README/SKILL.md 工具数与数据源列表同步至 16 tools

### 外部契约

- 无变化：`CoverageError` 类型与 message 语义、被消费表列名（期货单合约日线 `date,open,high,low,close,volume,hold,settle`；分钟表 `datetime,open,high,low,close,volume`）均保持不变，契约回归测试持续锁定；主连日线本就不在 quant-chart 消费范围（其列名归一无存量消费方风险）

## [2026-08-28] 品种覆盖扩展（二期，7 → 11 tools）

关联：[issue #1](https://github.com/jarvislee90s-dot/local-datasource/issues/1)；spec：`docs/superpowers/specs/2026-08-28-品种覆盖扩展-design.md`

### 新增

- `query_futures`：国内期货——单合约日线（全历史，含持仓量/结算价）、主连日线（约 158 日）、分钟（约 4 个交易日）、品种挂牌合约清单（六大交易所官方表）
- `query_index`：国内指数——沪深指数日线（新浪，2014 起）与中证系列日线（中证官网源，慢约 10 秒、无分钟）、沪深指数分钟（约 8 个交易日）
- `query_etf`：A股场内 ETF——日线（新浪，约 2012 起全历史，无复权）与分钟
- `query_options`：期权——ETF 期权（50/300/500/科创50ETF）与股指期权（IO/HO/MO）的到期月份、当月合约清单、单合约日线
- `query_stock` 新增 `period=min`（A 股分钟，腾讯源）与 `freq` 粒度（1/5/15/30/60）
- 共享层 `providers/common.py`：日期过滤、腾讯分钟通用路径、**分钟深度守卫**——请求超出源覆盖显式抛 `CoverageError`（继承 `ValueError`），message 含覆盖区间与补数指引，绝不静默返回残缺数据

### 变更

- 非法 `kind`/`period`/`freq` 枚举一律显式报错，不静默按默认处理
- ETF 带前缀代码与纯数字走同一套校验（股票/转债代码立即拒绝）
- SKILL.md / README 覆盖表、归一化总则、调用案例全面同步

### 外部契约

- quant-chart 消费契约 v1.1 对齐（CSV 读回、`CoverageError`），联调基线 `98cd3bd`，记录于 `docs/消费契约-quant-chart.md`

## [2026-07-03] 金融输入归一化 + 操作手册

- `resolve_stock_code`：股票名称（简称/全称）→ 代码候选（新浪 suggest API，全称反查；城投/非上市返回空候选）
- `query_bond(kind=issue_info)` 新增 `bond_issue`：按发行人名查最新一只债
- SKILL.md 重构为精简操作手册（速查表/工具要点/归一化总则/五步错误规范）

## [2026-07-02] 债券与可转债（5 → 7 tools）

- `query_bond`：国债收益率曲线、信用债发行信息（代码精确匹配/发行人查最新）、交易所行情
- `query_convertible_bond`：全市场一览（溢价率/评级/规模）、强赎回售下修条款、日/分钟 K 线、发行人正股三大报表（非上市发行人返回引导性提示）

## [2026-06-24] 初始版本（5 tools）

- MCP stdio server：`query_stock`（A/港/美）、`query_yfinance`（美股/全球，akshare 默认 + yfinance 备选）、`query_worldbank`、`query_arxiv`
- 统一 CSV 输出（utf-8-sig + 前 5 行预览）、零 API Key、本地直连公开接口
