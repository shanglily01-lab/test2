# AI 策略与顾问 — 完整说明（中文）

> 文档版本：2026-10-13 · 与 [`REQUIREMENTS_LOGIC_ZH.md`](./REQUIREMENTS_LOGIC_ZH.md) **v4.5.63** 对齐  
> **给人看的对照**：[`BRAIN_AND_BREAKOUT_OPERATOR_ZH.md`](./BRAIN_AND_BREAKOUT_OPERATOR_ZH.md)  
> **合约自选 §7.5**：`/watchlist` 手动限价/市价；限价可撤；价格优先浏览器直连币安合约 WS，3s 无 tick 则服务端 1s 补价；`manual_watchlist` 随实盘总开关仅 L0，成交瞬间同步。  
> **REQ-BRAIN §7.3**：超级大脑主权层（**首版已落地**；**对照期** DeepSeek 自动开仓暂保留）— 自有分析主判；DeepSeek 亦作探索/预测对照。  
> **破位 §7.2**：已落地模拟+实盘（`midline_long/short`，市值前 100）。  
> **现货镜像 §7.4**：模拟跟 BRAIN A1 + DeepSeek LONG，仅 L0；实盘由 `spot_live_enabled` 控制。  
> **实盘同步 / 闸门 / 15m 定方向 / 限价偏移 / BRAIN**：以 REQUIREMENTS 为准；本文侧重 AI/破位细节。

## 1. 总览

**主路径（v4.5.100）**：只留三条。大脑 B3 滞涨空、C1 破位空；破位 C3 突破当根多。A1/A2/B2/C4 与大脑回踩多停开。B3/C1 有结构信号就开，不再用 55% 胜率池。同一币 1 槽、两路合计最多 60 笔、同币冷却 12h。盈利 1h 冲高回落，峰值到 4.00% 才回撤 1.80 个点锁利。亏损满 2 小时看已收盘 5m 连续 3 根反向 K 线，满 8 小时仍亏即平；方向不对满 1 小时平。追高 C3、追空 C1 满 2 小时后行情企稳先平；急跌 **-200U** 封顶。  
**并行**：破位 `midline_long` 只做 C3 突破当根多，`midline_short` 不再开仓。DeepSeek 探索/预测已下线。  
**旧路径**：Gemini 交易已下线；DeepSeek 探索/预测自动开仓 **对照期暂保留**（与 BRAIN 并行对比；INV-BRAIN-07 暂缓）。

系统另保留 DeepSeek/GPT 等 LLM 模块代码供顾问确认与复盘；统一模拟仓 `account_id=2`。

```text
crypto-scheduler (app/scheduler.py)
  ├─ data_cache: candidate_pool (6min) → explore_prepared (15min)
  ├─ REQ-BRAIN brain_swing（每15s×5币轮询市值前300；发现即开；启动+75s）
  ├─ DeepSeek 探索/预测自动开仓：对照期并行（INV-BRAIN-07 暂缓）
  ├─ 中线 v2（midline_long/short）— 15min 轮询；多单回调买 / B3/C4 冲高卖；结构点出场（不限时）
  └─ （战术/情绪等按现网开关）

crypto-scheduler (每 15min)
  └─ DeepSeek 持仓顾问 tick（每仓 15min；浮盈转亏 urgent；**含** midline_* 与 brain_*）

crypto-app-main
  └─ position_sl_tp_monitor (1s)：大脑/破位无紧止损；盈利 1h 冲高回落 / 4% 后锁利 / 5% trail；亏损满 2 小时看 5m 三根反向 K 线，满 8 小时仍亏即平；方向不对满 1 小时平；急跌 -200U 封顶；保证金亏满 100% 仍强平

任意模拟开仓
  └─ paper_open_gate.gate_simulated_open()
```

| 类别 | 是否 LLM | 典型 source 前缀 | 实盘同步 |
|------|----------|------------------|----------|
| **超级大脑 BRAIN** | 量化主判 + DeepSeek 确认 | `brain_swing` | **是**（`live_trading_enabled` + **仅 L0**） |
| 主探索 | 是 | `deepseek_explore` / `gpt_explore`（gemini 已下线） | **对照期自动开仓保留**；GPT 仅模拟 |
| 主预测 | 是 | `*_predict` | **对照期 deepseek_predict 自动开仓保留** |
| 顶空底多 | 是 | `*_reversal` | 否 |
| 战术四策略 | 是 | `*_pullback` 等 | 否 |
| **中线做多/做空 v2** | **否（量化）** | `midline_long` / `midline_short` | **是**（`live_trading_enabled` + **仅 L0**） |
| **现货镜像** | 否（跟单） | `spot_brain` / `spot_deepseek_*` | **`spot_live_enabled`（成交瞬间；不进合约 LIVE_SYNC）** |
| 开仓/持仓顾问 | 是 | BRAIN/中线：**跳过开仓顾问，纳入持仓顾问（sell 只建议不执行）** | 探索/预测持仓 sell：`live_close_enabled=1` 且有映射时平交易所 |
| 情绪分析 | 是 | 不下单（Gemini 情绪已下线） | — |

### 1.1 REQ-BRAIN 要点（权威见 REQUIREMENTS §7.3）

- 标的 **市值前 300**；1H 近 1 周定大方向，15M 近 1 天定结构；实盘仍仅 L0  
- Big4 疲软（动量弱 + 相对成交量很低 → 量价波动小）→ 不开  
- 近 7 日×4h **方向对就算赢**，胜率 ≥55% 才开  
- DeepSeek：开仓**不经**开仓顾问；BRAIN 持仓进入 DeepSeek 持仓顾问复核（**不执行平仓**）  
- **入场/退出（v4.5.65）**：A1 回调确认后**市价**；按币评估 SL 2.5~4.5%；**结构点出场**（无硬 TP、无到期）；−80U；peak 落库/恢复
- 插针：影线>实体×2 仍统计；A1 不再因此改限价。其它限价超时必须取消，禁止转市价
- BRAIN 不经开仓顾问且全面排除 SmartExit；限价触价后、成交前重跑安全闸门  
- **实盘**：`brain_swing` ∈ `LIVE_SYNC_SOURCES`；`live_trading_enabled` 控制开仓同步；**仅 L0**；L1 模拟成交 SKIPPED
- 旧 DeepSeek 自动开仓：对照期暂保留；结束后 INV-BRAIN-07  
- **Web**：`/brain_strategy`；API `/api/brain-swing`（含 `/orders`）  

**BRAIN v2（§7.3.10–7.3.15，首版已落地）**：  
- Playbook 场景覆盖：趋势延续(A)、冲击反应(B)、破位/假破(C)、不可交易(D)  
- 信号字典：EMA/结构/RSI/量价/冲击/破位/Big4/费率等 30+ tag  
- 全量机会落库 `brain_opportunities`（含未开仓；影子 PnL 字段预留）  
- 分向胜率：`win_prob_long` / `win_prob_short` 分列；绝对≥55% + 相对差≥5pp  
- 评估报表：按 playbook 聚合（API `/api/brain-swing/playbook-stats`）  
- 实现：`brain_playbook.py` · `brain_opportunity_store.py` · orchestrator **15s tick 轮询** · `/api/brain-swing/live`  

---

## 2. 共用数据与 Prompt 约定

### 2.1 数据缓存

| 缓存表 | 刷新频率 | 用途 |
|--------|----------|------|
| `data_cache.candidate_pool_snapshot` | 6 分钟 | 全市场候选 + 1h/15m K 线叙事（24 根趋势 + 近 6 根明细） |
| `data_cache.explore_prepared_snapshot` | 15 分钟 | `explore_prepared_bundle`：universe + global_ctx，主探索/战术/反转 **只读** |
| `data_cache.settings_cache` | 1 分钟 | 方向闸门 `allow_long` / `allow_short` 等 |

**禁止** `refresh_candidate_pool` 开头全表 `DELETE`（已改为 UPSERT）。探索应使用 `load_candidate_pool_for_explore()`，避免回退 `kline_data` 慢查询占锁。

### 2.2 生产 Prompt 语言（2026-06-05 已回滚中文）

| 模块 | 生产入口 | 说明 |
|------|----------|------|
| 主探索 | `build_explore_prompt()` → `build_explore_prompt_zh()` | `ai_explore_prompt.py` |
| 主预测 | `build_predict_prompt()` → `build_predict_prompt_zh()` | `ai_predict_prompt.py` |
| 战术四策略 | `build_strategy_prompt()` → `build_strategy_prompt_zh()` | `ai_tactical_explore_prompts.py` |
| 顶空底多 | `build_reversal_explore_prompt()` → 中文模板 | `ai_reversal_explore_prompt.py` |
| 开仓顾问 | `build_open_advisor_prompt()` | 中文 rubric（三教师共用） |
| 持仓顾问 | `PositionAdvisorCore._build_prompt()`（`advisor_core`） | 中文；DeepSeek 继承 |
| GPT system | `GPT_JSON_SYSTEM_ZH` | `gpt_*_worker` / 战术 GPT |

A/B 对照仍可用 `*_en()` 与 `scripts/benchmark_*_prompt_lang.py`。

### 2.3 共用硬门槛

- **主探索/预测**：`explore_catalyst_technical_ok`（文案 + **真实 15m OHLC**）+ 置信度 ≥ **0.75**（`EXPLORE_CONFIDENCE_THRESHOLD` / `PREDICT_CONFIDENCE_THRESHOLD`）。
- **DeepSeek LONG**：额外 `deepseek_long_entry_quality_ok`（conf≥**0.82**、RSI≤68、距7d高≥3%、拒追涨）；SHORT 仍 0.75。
- **战术四策略**：`tactical_catalyst_ok` + 置信度 ≥ **0.55**。
- **顶空底多**：`reversal_catalyst_technical_ok` + 置信度 ≥ **0.65**。
- LLM 候选池：技术面评分 **TOP50**（`prepare_universe_for_llm`），非按 24h 涨跌幅排序。

---

## 3. 主探索（Gemini / DeepSeek / GPT）

### 3.1 职责

每 4 小时从候选池挑选事件/结构型机会，输出 LONG/SHORT，通过闸门后开模拟单。

### 3.2 代码入口

| 教师 | Worker | 调度 |
|------|--------|------|
| Gemini | `explore_worker_impl.run_explore_round`（壳 `gemini_explore_worker`；已下线） | — |
| DeepSeek | `deepseek_explore_worker.run_explore_round` | 同上 |
| GPT | `gpt_explore_worker.run_explore_round` | 同上 + `gpt_explore_next_due_utc` |

启动错峰（`scheduler_init`）：Gemini +15s，DeepSeek +90s，GPT +120s。

### 3.3 防重与状态

- 距上次 `status='ok'` **≥ 4h** 才跑（`manual` 可绕过）。
- 进行中：`gemini_explore_runs.status='partial'`（**勿写 `running`**，ENUM 会截断）。
- 进程锁：上一轮未结束则跳过（异常若持续 >15min 需排查）。

### 3.4 模拟单参数

| 项 | 值 |
|----|-----|
| 保证金 | 1000 U |
| 杠杆 | 5x |
| 计划持仓 | **4h**（`AI_POSITION_HOLD_HOURS`） |
| SL / TP | **3% / 5%** |
| source | `gemini_explore` / `deepseek_explore` / `gpt_explore` |

**DeepSeek 探索选币**：仅 **L0 白名单 + L1**（`load_l0_l1_scan_symbols` ∩ candidate_pool），不扫未评级/全市场，节省 token。

### 3.5 Kill Switch（`system_settings`）

| Key | 典型默认 |
|-----|----------|
| `gemini_explore_enabled` | 0 |
| `deepseek_explore_enabled` | 0 |
| `gpt_explore_enabled` | 0 |

### 3.6 实盘

- **`gemini_explore` / `deepseek_explore`**：`check_live_open_allowed()` 通过后 `_sync_to_live()`（见 §11）。
- **GPT 探索**：仅模拟。

### 3.7 数据表

`{gemini,deepseek,gpt}_explore_runs` / `*_explore_verdicts`

### 3.8 Web / API

- 页面：Gemini 独立页面已下线；旧 `/gemini_explore` 兼容跳转到 `midline_strategy`，主页面为 `templates/deepseek_explore.html`
- 手动：`POST /api/deepseek-explore/run-now`、`POST /api/gpt-explore/run-now`

---

## 4. 主预测（Gemini / DeepSeek / GPT）

### 4.1 职责

每 `max_hold_hours`（**距上次 status=ok**）给出方向概率（bullish/bearish），达标则开模拟单；**不走探索的事件叙事**，但共用 catalyst 技术门槛。Gemini 读技术面 TOP50；**DeepSeek 预测仅扫 L0 白名单 + L1**（不扫未评级/全市场），禁止 `price_stats`+kline 扫库；建数只读缓存；软锁过期可抢占。

### 4.2 代码入口

| 教师 | Worker | 调度 |
|------|--------|------|
| DeepSeek | `deepseek_predictor.run_predict_round` | 同上 + `deepseek_predict_next_due_utc` |
| GPT | `gpt_predictor.run_predict_round` | `gpt_predict_next_due_utc` |

启动补跑：+45s / +50s / +55s（**勿用 scheduler_init 跑预测**）。
**非墙钟槽**：满 `max_hold_hours` 即 due；无 ok 立即跑；进程锁防并发。

### 4.3 参数与门槛

与主探索相同：**持仓读 `max_hold_hours`、SL/TP 读系统设定、5x、conf≥0.75、catalyst+OHLC gate**；DeepSeek LONG 另走 `deepseek_long_entry_quality_ok`（conf≥0.82 等）。弱 catalyst / OHLC 不支持 → `skipped_weak_catalyst`。

### 4.4 Kill Switch

| Key | 典型默认 |
|-----|----------|
| `gemini_predict_enabled` | 1 |
| `deepseek_predict_enabled` | 0 |
| `gpt_predict_enabled` | 0 |

### 4.5 实盘

- **`deepseek_predict`**：`_sync_to_live()` + `check_live_open_allowed`（TOP50/白名单）。
- **Gemini / GPT 预测**：仅模拟。

### 4.6 数据表

`{gemini,deepseek,gpt}_predict_runs` / `*_predict_verdicts`

---

## 5. 顶空底多（反转探索）

### 5.1 职责

识别 **顶部反转做空**（`top_reversal` → SHORT）与 **底部反转做多**（`bottom_reversal` → LONG）。

### 5.2 代码入口

- Worker：`gemini_reversal_explore_worker` / `deepseek_reversal_explore_worker` / `gpt_reversal_explore_worker`
- 共用 runner：`reversal_explore_runner.run_reversal_explore_round`
- Prompt：`ai_reversal_explore_prompt.py`（生产 EN）

### 5.3 调度

纳入 `tactical_explore_scheduler` 的 **15 个任务** 中的反转槽位；**4h 周期 + 15min 轮询**认领 `tactical_{source}_next_due_utc`。**无独立 kill switch**。

### 5.4 参数

| 项 | 值 |
|----|-----|
| SL / TP | **3% / 5%**（`REVERSAL_SL_PCT` / `REVERSAL_TP_PCT`） |
| 持仓 | 4h |
| 置信度 | ≥ **0.65** |

### 5.5 数据表

`{gemini,deepseek,gpt}_reversal_explore_runs` / `*_verdicts`（migration 008）

---

## 6. 战术四策略探索

### 6.1 策略与固定方向

| profile | 中文名 | 方向 |
|---------|--------|------|
| `pullback` | 回调做多 | LONG |
| `chase` | 追涨做多 | LONG |
| `rebound` | 反弹做空 | SHORT |
| `dump` | 杀跌做空 | SHORT |

### 6.2 代码入口

- `tactical_explore_workers.py`：四策略 × 三教师 → `run_tactical_explore_round`
- 调度：`tactical_explore_scheduler.py`（**15 任务**：5 策略 × 3 教师）
- Prompt：`ai_tactical_explore_prompts.py`（生产 EN）

### 6.3 参数

| 项 | 值 |
|----|-----|
| 置信度 | ≥ **0.55** |
| SL / TP | 默认 **3% / 5%**（`ReversalExploreConfig` 默认，与主探索一致） |
| 持仓 | 4h |
| GPT 每轮 entry 数 | 2–3（`GPT_TACTICAL_MIN/MAX_ENTRIES`） |

代码层预检与 prompt 对齐：追涨 RSI≤68、`below_7d_high` 距离；回调 RSI、7d 高等（见 `tactical_catalyst_ok`）。

### 6.4 数据表

`{teacher}_{pullback,rebound,chase,dump}_explore_runs` / `*_verdicts`（migration 009、017）

---

## 6.5 中线做多/做空 v2（量化，非 LLM）【已落地 · 见 REQUIREMENTS §7.2】

### 6.5.1 职责

`config.yaml` 市值前 100，**不调用 LLM 开仓**。只做 C3 突破当根多（见需求 §7.0）。**跳过**开仓顾问；**纳入** DeepSeek 持仓顾问（**sell 只建议不执行**）。15m RSI 只管何时买。与大脑合计同一币 1 槽、最多 60 笔。退出：无紧止损；盈利 1h 冲高回落；峰值 ≥4.00% 且未到 5% 时回撤 1.80 个点锁利；亏损满 2 小时看已收盘 5m 连续 3 根反向 K 线，满 8 小时仍亏即平；方向不对满 1 小时平；追高 C3、追空 C1 满 2 小时后行情企稳先平；急跌 -200U 封顶。**不参与** SmartExit。

旧四路 `gemini/deepseek_midline_*`：**停调度并移除**。

### 6.5.2 代码入口（落地后）

| 组件 | 路径 |
|------|------|
| 常量 | `midline_swing_config.py` · `structure_swing_exit.py` |
| 扫描 | `midline_swing_scanner.py` · `entry_timing.py` |
| Worker | `midline_explore_worker.py`（可改名 `midline_worker`） |
| API / Web | `midline_swing_api.py` · **原 Gemini 探索页整页**为破位策略/机会分析 |

调度：`scheduler.py` **独立**每 **4h**（`midline_long` / `midline_short`）。

### 6.5.3 模拟单参数

| 项 | 值 |
|----|-----|
| source | `midline_long` / `midline_short` |
| 保证金 | 1000 U |
| 杠杆 | 5x |
| 计划持仓 | **不限时**（结构点出场） |
| SL / TP | **止损 2.0–3.0%**（按 Playbook）；无硬止盈；−120U 熔断 |
| 限价偏移 | **做多 −1% / 做空 +1%** |
| 限价超时 | **4h** |

非中线仍读 `system_settings.paper_limit_long/short_offset_pct`（默认 0.5%，Web 可调 0.1~1%）。

信号默认硬规则（v2.1 放宽回踩/反抽）、机会分析页字段：见 `REQUIREMENTS_LOGIC_ZH.md` §7.2.4–7.2.5。

### 6.5.4 实盘

- ∈ `LIVE_SYNC_SOURCES`；随 `live_trading_enabled` / `live_close_enabled`；**仅 L0**；成交瞬间同步，打开开关不回填。旧四路 `*_midline_*` 仍不实盘。

### 6.5.5 Kill Switch

`midline_long_enabled` / `midline_short_enabled`（替换旧四路 `*_midline_*_enabled`）。系统配置「策略与模式」与破位策略页可开关。

---

## 7. 开仓顾问（Open Advisor）

### 7.1 流程

```text
gate_simulated_open (paper_open_gate.py)
  → resolve_open_advisors(source)
  → 按序调用各教师 review_open
  → 任一 reject 则不开仓；API 异常则降级放行
```

### 7.2 路由（`open_advisor_routing.py`）

| source 模式 | 审查方 |
|-------------|--------|
| `gemini_explore` / `gemini_predict` | 仅 Gemini |
| `midline_long` / `midline_short`（及落地前残留旧 `*_midline_*`） | **跳过**（`skip_open_advisor=True`） |
| `brain_swing`（及 `brain_*`） | **跳过**开仓顾问；持仓纳入 DeepSeek 顾问复核（硬 SL + 结构点出场） |
| 其他 source | 仅 DeepSeek |

### 7.3 审查步骤（`open_advisor_strategy_rubrics.py`）

1. `check_direction_gates` — `allow_long` / `allow_short`（英文拒绝文案）
2. `check_expected_side` — 策略固定方向
3. `precheck_open_advisor` — 战术量化硬线（RSI、7d 距离等）
4. LLM：`decision` = `approve` | `reject`，`reason` **英文**（≤120 words）

按 `source` 映射 profile：`explore` / `predict` / `pullback` / `btc_momentum`…（见 `resolve_strategy_profile`）。

### 7.4 Kill Switch

| Key | 说明 |
|-----|------|
| `open_advisor_enabled` | Web 总开关 |
| `gemini_open_advisor_enabled` | 默认 1 |
| `deepseek_open_advisor_enabled` | 默认 1 |
| `gpt_open_advisor_enabled` | 默认 1 |

### 7.5 记录

`gemini_advisor_reviews` / `deepseek_advisor_reviews` / `gpt_advisor_reviews`（`review_type=open`）

Web：`/gemini-advisor-reviews`（展示三教师记录）

---

## 8. 持仓顾问（Position / Hold Advisor）

### 8.1 职责

模拟仓 OPEN 且持仓 **≥15 分钟** 后请求 LLM：`hold` | `observe` | `sell`。

- **调度**：`crypto-scheduler` 每 **15 分钟** tick 一次  
- **复审间隔**：每仓 **15 分钟**；**浮盈转亏** → urgent 立即再审  
- **浮盈转亏**：上次审核浮盈、现已亏损 → **立即 urgent 再审**（不等间隔）

### 8.2 代码入口

| 教师 | 类 | 监管 source |
|------|-----|-------------|
| Gemini | `gemini_position_advisor.GeminiPositionAdvisor.tick` | `gemini_explore` / `gemini_predict` |
| DeepSeek | `deepseek_position_advisor` | 其他 source（**含** `midline_*` 与 `brain_*`） |

`crypto-scheduler` 每 **15 分钟** 调用 Gemini / DeepSeek 两个 tick。

### 8.3 决策依据（中文 prompt）

- **探索/预测**：近 **16 根 15m**（4h 窗口）K 线表 + 量价/RSI；1h 交叉验证；盈利侧 ROI≥**+8%** 且 15m **明确**转弱 → 倾向 observe/sell  
- **BRAIN / 破位**：`HOLD_ADVISOR_STRUCTURE_JSON_SYSTEM_ZH` — **不限持仓时长**；做多等到合适高点、做空等到合适低点；禁止因小时数/小幅回吐/RSI 超买 sell；注入当前 `compute_structure_exit` 状态；`_temper_structure_swing_hold` 在结构点未到时把 sell 打回 hold  
- **Big4**：仅辅证，**不得单独触发 sell**；**Big4 偏多时多单禁止仅凭 RSI 超买/高位背离 sell**（`_temper_bull_overbought_sell`）  
- **亏损分档**（仅探索/预测）：轻微 >-5%、中度 >-12%、严重 ≤-15%；深亏 `hold` 经 `_temper_losing_hold` 统计复核。结构仓跳过 `_temper_profitable_hold` / `_temper_losing_hold`  
- **程序化锁利**：探索/预测 `ai-trail-tp`（peak≥3% 回撤≥1%）；**BRAIN/破位**结构点优先。1h 冲高回落和错过高低都要求本仓最好价到过该极值 1.50% 以内，入场前的旧高不算卖点。峰值 ≥4.00% 且未到 5% 时，回撤 1.80 个点走 `structure_profit_keep`；落到 ≤+0.15% 才走回吐兜底。持仓时长不再把小浮盈平掉（取消 `structure_stale_take`）
- **DeepSeek soft-sl**：grace 45min；no_follow 须≥60min 且价格亏≈2.2%（匹配 15m×4h 开仓，避免早期闷杀）— **仅探索/预测**
- **BRAIN/中线**：顾问 **suggest-only**（`advisor_suggest_only`）；sell 不调用 `_close_live_position`

### 8.4 sell 后果

- **探索/预测**：始终关闭模拟仓；`live_close_enabled=1` 且有映射时平实盘。
- **BRAIN / 中线**：只记 observe，**不关仓**。安全网为结构高/低点（须是本仓到过的极值）、错过/回吐锁利、5% trail。持仓时长不单独止盈。

### 8.5 Kill Switch

`gemini/deepseek/gpt_position_advisor_enabled`，Web 统一项 `position_advisor_enabled`

---

## 9. Gemini 市场情绪

- **状态**：Gemini 情绪分析 API / 调度 / 独立页面均已下线
- **调度**：**每 8 小时**（`scheduler.py`；非交易）
- **开关**：`gemini_sentiment_enabled`（默认 1）
- **表**：`gemini_sentiment_runs`
- **API**：`POST /api/gemini-sentiment/run-now`

---

---

## 11. 实盘闸门（共用）

`app/services/trading_gates.py`（`LIVE_SYNC_SOURCES`）：

| 设置 | 含义 |
|------|------|
| `live_trading_enabled` | **开仓**同步总开关 |
| `live_close_enabled` | **平仓**同步总开关（模拟平仓、持仓顾问 sell、引擎关仓） |
| `live_top50_required` | 开仓：在 `top_performing_symbols`（每 4 小时刷新 TOP50）可开实仓 |
| `live_whitelist_enabled` | 开仓：`rating_level=0` 可开实仓 |
| `blacklist_level3_enabled` | **已废弃**（L2+/锁定恒禁模拟+实盘；保留仅为兼容） |

**开仓按 source 白名单**（`LIVE_SYNC_SOURCES`）：DeepSeek 探索/预测 + **BRAIN** + **破位 `midline_long/short`**。GPT/战术/反转/已下线 Gemini 等只写模拟仓。

**北京时间实盘开仓时段**：仅 **10:00-16:00**、**22:00-次日04:00** 允许同步/直接开实盘；服务器 UTC 对应 **02:00-08:00**、**14:00-20:00**。模拟开仓不受该时段限制。

**开仓检查链**（`check_live_open_allowed`）：`live_trading_enabled` → source ∈ `LIVE_SYNC_SOURCES` → `check_live_symbol_allowed`（**仅 L0 白名单** `rating_level=0`；L1/L2/L3 拒绝）。`live_top50_required` 等设置已废弃，不再参与开仓判断。

**平仓**：只认 `live_close_enabled` + `live_futures_positions.paper_position_id` 绑定；**不**再查 source/TOP50/白名单。

每账号 OPEN 上限 **20** 仓。

---

## 12. 调度与运维要点

| 现象 | 含义 |
|------|------|
| `上次成功距今 Xh < 4h, 跳过` | 正常防重 |
| `距上次成功不足 Nh 剩余 Xmin` | 探索/预测正常防重 |
| `上一轮还未结束` 持续 >15min | 异常：锁未释放或慢 SQL |
| 仅 `一轮开始` 无 `一轮结束` | 异常：线程卡死 |

日志：`logs/scheduler_YYYY-MM-DD.log`（非 journalctl 主输出）。

部署 Python 变更后：`sudo systemctl restart crypto-scheduler`（**只重启一次**）。

---

## 13. 校验与 KPI

| 脚本 | 用途 |
|------|------|
| `validate_explore_predict_prompts.py` | 主探索/预测门槛与 EN prompt |
| `validate_tactical_explore_prompts.py` | 战术 + 反转 |
| `validate_open_advisor_rubrics.py` | 开仓/持仓 prompt 结构 |
| `validate_open_advisor_routing.py` | 顾问路由 |
| `ai_win_rate_report.py` | 近 7 日按 source 胜率；日胜率 <40% 且 ≥3 笔 → 必须优化 |

---

## 14. 相关源文件索引

| 路径 | 说明 |
|------|------|
| `app/scheduler.py` | 全部 AI cron |
| `app/services/ai_explore_prompt.py` | 主探索 prompt + catalyst |
| `app/services/ai_predict_prompt.py` | 主预测 prompt |
| `app/services/ai_tactical_explore_prompts.py` | 战术四策略 |
| `app/services/ai_reversal_explore_prompt.py` | 顶空底多 |
| `app/services/ai_big4_prompt.py` | Big4 块 |
| `app/services/explore_prepared_bundle.py` | 共享 universe |
| `app/services/explore_worker_impl.py` | 探索共用实现（经 `explore_worker_common`；旧 `gemini_explore_worker` 为壳） |
| `app/services/explore_universe_utils.py` | 探索 universe/setting 共用工具（原 `gemini_swan_worker` 抽出） |
| `app/api/advisor_api.py` | 顾问审核 API（`/api/advisor`） |
| `app/services/tactical_explore_scheduler.py` | 15 槽位调度 |
| `app/services/paper_open_gate.py` | 开仓闸门 |
| `app/services/open_advisor_strategy_rubrics.py` | 开仓 rubric |
| `app/services/advisor_review_store.py` | 顾问审核表通用写入 |
| `app/services/position_advisor_impl.py` | 开仓/持仓顾问共享实现（经 `advisor_core`；旧 `gemini_position_advisor` 为壳） |
| `smart_trader_service.py` | 顾问 tick + 部分 gate 调用 |

英文对照文档：[AI_STRATEGIES_AND_ADVISORS_EN.md](./AI_STRATEGIES_AND_ADVISORS_EN.md)
