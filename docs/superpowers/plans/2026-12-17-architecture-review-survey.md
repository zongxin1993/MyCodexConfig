# 架构审查方案（codex-architecture-review）调研评估

日期：2026-12-17 · 调研人：Hermes · 输入：ChatGPT 方案粘贴件（工程结构与代码架构审查 P0）

## 一、结论先行

方向正确，但要修正一个关键认知：**这个方案 70% 的能力 MyCodexConfig 已经有了**，
缺的不是"再建一套分析器"，而是三样东西：①一个把它们串起来的编排 Skill；
②真正空缺的两层（函数调用关系、变更影响面）；③把图渲染成报告的确定性出口。
三个候选工具（Serena / Archify / Graphify）都不建议进入阻断链路：Archify 值得作为
**展示前端**试用，Serena/Graphify 属于交互编码/上下文场景，与审查门禁的目标不同。

## 二、现状盘点（方案声称"已支持"的部分，实际在仓库里的位置）

| 方案声称 | 实际实现 | 成熟度 |
|---|---|---|
| crate 级依赖检查 | `workflow/architecture.py::cargo_graph`（cargo metadata 解析 + forbidden_edges 策略 + **baseline 棘轮**：new/preexisting/resolved 三分类，BLOCKED/PASS） | 已有，CI 绿 |
| CMake target 依赖 | 同上 `cmake_graph`（CMake File API） | 已有 |
| Python import 检查 | 同上 native 模式 | 已有 |
| Rust Analyzer 定义/引用/trait 实现查询 | `workflow/rust_lsp.py`（LSP 客户端：definition/references/implementation 三方法）+ `rust_navigation.py`（bwrap 沙箱、快照绑定、deadline、负控）——这是 CI 上有证据纪律的导航 lane | 已有且带证明链 |
| ast-grep 结构化搜索 | install payload 捆绑 bin/ast-grep | 已有 |

方案表格里的"Workspace 层循环依赖检查"：evaluate 目前只做 forbidden_edges 交集，
**无环检测**——图已在手，Tarjan SCC 约 20 行，属低成本补漏。

## 三、八层可行性判定（决定哪些进确定性脚本、哪些归 LLM、哪些放弃）

| 层 | 判定 | 依据与做法 |
|---|---|---|
| Workspace | **纯确定性，90% 已有** | cargo_graph + 补 SCC 环检测 + 方向策略（R4 同款：crates/ 禁依赖 plugs/根包） |
| Crate | 混合 | 公开接口清单=机械（ast-grep 提 pub 面 / 后续 rustdoc JSON——注意仓库钉 stable 1.99.1，rustdoc JSON 需 nightly，一期用 ast-grep）；职责划分=LLM 对照五段式 README（README 机械门已在条款表 R6） |
| Module | **可机械补** | crate 内 `mod`/`use crate::` 边提取（ast-grep 规则或 stdlib 正则），advisory 层够用；不建议上完整名字解析 |
| Type | 半机械 | trait/impl 清单与耦合计数用现有 LSP implementation 查询；"职责与耦合是否合理"是 LLM 判断 |
| Function | **真空缺，可做但有边界** | rust-analyzer 支持 callHierarchy（prepare/incoming/outgoing）。但全仓调用图在 87 万行级 workspace 上成本失控——**必须按"变更符号"局部展开**，与 Change 层绑定，不做全量持久图 |
| Interface | LLM + 机械代理 | 参数/错误语义设计是判断力活；机械代理：`#[must_use]` 覆盖率、Result 错误类型清单、clippy 子集 |
| State | LLM + 机械代理 | 状态归属靠 README"状态与生命周期"章节 + LLM；机械代理：static/thread_local/Drop/锁 清单 |
| Change | **真空缺，价值最高** | git diff → 文件→crate 映射 → 反向依赖闭包（图在手，一行 BFS）→ 受影响 crate 的导航查询定向展开 → 影响报告。这是把已有能力变成日常生产力的枢纽 |

方案示例图的六段管线（当前代码与改动→Cargo 依赖→Rust 语义引用→模块接口→约束审查→影响报告）
成立，但注意：**mermaid 必须由确定性脚本从图 JSON 直接渲染**（约 30 行），
LLM 只准引用图节点/边或 file:line 写报告文字——否则图会 hallucinate 边，
违反本仓库"advisory 不得动摇阻断语义、一切声明要有 source-bound 证据"的既有纪律。

## 四、三个候选工具评估

### Serena (oraios/serena) — 不采纳进审查链
- 现状：32.2k★，活跃（12-14 有 push），v2.1，REPL 式 agent 接口；LSP 层 SolidLSP 是 MIT，**Serena 本体 GPL-3.0-or-later**
- 定位：给编码 agent 提供 IDE 级符号检索/编辑/重构，是**写代码**的杠杆，不是审查门禁
- 与 MCC 冲突点：①功能与现有沙箱化 rust-analyzer 客户端重叠，而 MCC 版带快照绑定、负控、CI 可复现证明——Serena 会话态给不了这种证据链；②GPL 边界：作为用户机器上的独立 MCP server 使用无碍，**捆绑进 install payload 则污染整个包的许可**，红线；③再引一个 Python 运行时进 runtime
- 结论：你个人交互开发时可自行挂 Serena（对 Codex/Claude Code 确实好用），MCC 的审查链保持自研 LSP 客户端不依赖它

### Archify (tt-a1i/archify) — 试用为展示前端，不进门禁
- 现状：Agent Skill，v3.3.0（2026-11-23）起内置 **Architecture Diagnosis**：依赖星图 + 3D 模型 + 排序 findings（环、耦合、复杂度热点、layer-rule 违例），支持 Rust，单 revision 静态分析，输出**离线单 HTML**，每条 finding 链接源码并附 agent 修复任务；适配 Claude Code/Codex CLI/Cursor
- 与方案期望的输出形态高度吻合（比 mermaid 强），且就是 Codex skill 格式，接入成本≈0
- 保留意见：①年轻项目，findings 质量无第三方验证；②它自带一套静态分析，与本仓 `check_architecture` 的 forbidden_edges + baseline 棘轮**是两套账**——layer 规则要各自维护，且它没有"新增 vs 存量违规"三分类，这正是 OnlyAlpha 87 万行存量库最需要的棘轮纪律；③"findings come from static analysis of one revision"——它自己不承诺可复现证据链
- 用法边界：**门禁结论 = check_architecture JSON（棘轮、BLOCKED/PASS）；Archify 只消费我们的图 JSON 做可视化**（或临时诊断跑一发全仓分析）。它的 Atlas 图适合给人看，不适合做 CI 判据

### Graphify (Graphify-Labs/graphify) — 暂不引入，留一个观察点
- 现状：v8 活跃（12-13 有 commit），代码+文档+SQL 的知识图谱，社区检测、Obsidian 报告、自更新，为 agent 上下文省 token
- 定位差异：面向"agent 理解系统全景"，非语义精确的依赖审查（非 LSP 精度）；运维面（自更新图谱基础设施）对单人项目偏重
- 唯一观察点：把 AGENTS.md/ADR/Constitution 与代码组件连进同一张图，理论上能服务"独立审查输入"里的**规范↔组件追溯**；等 P0 落地后有需要再试点，且只读试点

## 五、方案点名的五条 OnlyAlpha 检查 → 已有条款映射

| 方案要查的 | 对应条款（2026-12-11 结构条款表） | 机械性 |
|---|---|---|
| crates/ 反向依赖产品宿主 | R4 依赖方向门（cargo metadata + manifest_path 前缀 + 第三方 path 登记双匹配） | 纯机械，红线 |
| 市场/券商逻辑进通用内核 | R4 + 语义代理：内核 crate 中 `match.*(Backtest|Sim|Live|Venue|Broker)` 模式枚举即报表（条款表四.2） | 代理机械，裁决靠 LLM |
| Backend 重复实现基础库能力 | LLM 对照 + references 查询证据（"能力 X 的公开入口有 N 个调用方，Backend 内出现同构实现"） | LLM+证据 |
| 第二正式事实归属 | Constitution 语义（AGENTS.md 第 30/40 行）→ LLM 审 README"状态与生命周期"章节 + 持久化写入点清单 | LLM+机械清单 |
| 局部需求引入过多抽象 | 机械代理：新增 pub 面中零调用方比例、per-diff 新类型数/调用点数比 | 代理机械 |

注意与 Daily Audit LLM 审计系列的既有分工：**可机械化的发现要沉淀成新 R 条款
（确定性门禁），LLM 只留在语义层**——方案如果反过来把机械检查也交给 agent 每次重跑，
就是在重造 #158/#160 那类"重要约束不在任何门上"的事故。

## 六、建议落地路线（按仓库惯例：advisory 与门禁分离）

**P0（一周内，纯整合）**
1. `scripts/architecture_report.py`（确定性、stdlib）：输入 root + policy + 可选 diff base；
   输出单一 JSON 证据（复用 `evaluate()` 棘轮 + 新增 SCC 环检测 + 反向可达闭包
   + ast-grep pub 面清单）+ 从同一 JSON 渲染 mermaid/dot（LLM 不得手绘图）
2. `skills/codex-architecture-review/SKILL.md`：编排层——按八层清单驱动，
   引用报告每条声明必须绑定图节点/边 id 或 file:line；工具缺失如实报告不编造
   （与现有 skill 的"缺失能力如实声明"文风一致）
3. 注册 install 白名单 + 计划文档 + 回归测试（沿用 check_architecture 测试模式）

**P1**：rust_lsp 客户端加 callHierarchy 三方法（prepare/incoming/outgoing），
导航 lane 增加 call-hierarchy 证据形态（负控沿用 analyzer 生命周期模式）；
模块级 mod/use 图（ast-grep 规则包）。

**P2（观察后做）**：Archify 消费 P0 JSON 的渲染适配器；rustdoc JSON（等工具链或
改用 cargo-public-api 评估）；Graphify 文档追溯试点。

**明确不做**：全仓持久调用图；Serena/Graphify 进 payload；LLM 直接产出结构结论
而无证据指针；用 Archify findings 替代 forbidden_edges 棘轮。

## 七、风险清单

1. **调用图成本失控**——已按"变更符号局部展开"约束；全量跑必须显式授权
2. **rustdoc JSON 需要 nightly**，与钉 stable 1.99.1 冲突（一期绕开）
3. **Archify 的许可与维护成熟度**——只进展示面，出问题可整体摘除
4. **GPL 传染边界**（Serena）——已排除出 payload，仅允许用户级外置
5. **报告与门禁语义漂移**——报告永远标注 BLOCKED/PASS 来自棘轮 JSON 的哈希引用，
   advisory 层不得改写（对齐本仓"advisory 不改阻断语义"既有红线）
