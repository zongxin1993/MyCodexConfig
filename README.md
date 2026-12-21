# MyCodexConfig

## 需求分析与澄清

开启 MCC 后，每项开发任务在规划前都要执行[内置 GrillMe](skills/codex-workflow/references/grillme.md)。先核对源码和已确认事项。需求明确时直接说明分析结论和无需提问的依据。有歧义时，每轮集中列出当前可决定的问题、建议和理由。按提示直接回复，例如 `答 0123456789 Q1=A; Q2=?`，使用当轮实际短码和题号。遗漏或填 `?` 的题目留待追问。只填写可以写入计划的简短决定。延期需明确本次无影响及理由，不适用也需说明依据。旧版整轮记录需用 `新任务：` 重新分析。

可信 Guard 会检查规程读取、任务记录和逐轮答复关联。澄清内容变化后需重新登记计划、审批和审查。旧任务也需要补齐记录。独立审查负责核对答复含义和遗漏。未启用可信 hooks 时只能按指引执行，无法证明门禁生效。只读问答和关闭 MCC 的会话免除该流程。

“审计当前还有哪些需求和功能没有实现”之类的只读询问会保留原任务和验收记录。“审计并修复”会按开发请求处理。需要明确切换任务时使用 `新任务：`。会话开关、计划批准和 GrillMe 答复仅接受直接用户事件，恢复消息和工具派生事件没有相同权限。

## 从需求示例到验收

有多种合理解释时，用一个能区分结果的例子澄清。例如同一请求键换了内容，究竟要拒绝还是覆盖，先查现有规则再决定是否提问。原生项目可在已有 GrillMe 记录里按需使用 `rules`。可移植项目沿用 `clarification.examples`。[示例契约](examples/contract.mapped.json) 中两个行为任务复用查询逻辑，通过 `depends_on`、`acceptance` 和 `examples` 关联任务、验收和例子。旧格式仍然可用。

用 `python3 -m workflow.traceability --baseline old.json --current new.json --policy examples/project-quality.python.json` 查看任务、验收、示例及引用变化。核对变更前后的实际覆盖，区分等价替换和降低要求。整组通过不会自动标记单条验收通过。

Spec Kit 草案为每条 FR 和每个编号的 Given/When/Then 场景创建单独验收。按任务的 `acceptance` 和验收的 `examples` 回查原例。无场景的故事会生成待复核的回退例子，批准保持 PENDING。

## 按需缩小上下文和验证高风险规则

计划审查通过后，如果多处同名实现让定位变得困难，可以先从搜索结果选出少量候选行段，再运行只读的 `context`。从 MCC 仓库根目录试用下面的命令。

```sh
python3 tools.py context --root examples/rust-navigation-evidence \
  --focus '{"path":"nav-core/src/lib.rs","line":15,"end":17}' \
  --candidates '[
    {"path":"nav-core/src/lib.rs","line":1,"end":3,"origin":"ast"},
    {"path":"nav-adapter/src/lib.rs","line":5,"end":9},
    {"path":"nav-adapter/src/lib.rs","line":15,"end":19},
    {"path":"nav-adapter/src/lib.rs","line":21,"end":22},
    {"path":"nav-adapter/src/lib.rs","line":24,"end":25},
    {"path":"nav-adapter/src/lib.rs","line":27,"end":29},
    {"path":"nav-app/src/lib.rs","line":4,"end":6},
    {"path":"nav-app/tests/contract.rs","line":1,"end":5},
    {"path":"nav-app/tests/contract.rs","line":7,"end":10}
  ]'
```

默认选中 `Basic`、调用方 `output` 和 `dispatch_contract`，排除无关的同名函数和 `profile_specific`。追加 `--feature nav-adapter/alternate` 后，`Basic` 仍实现接口，`Selected` 改指 `Alternate`。只在需要语义证据时添加 `--toolchain` 和实际 Rust 工具链目录。缺少工具时核对降级原因并回到源码验证。详见[输入、预算和证据边界](skills/codex-execution/references/verification.md#task-context)。

只知道候选文件时，可将上例的 `--candidates` 和数组换为 `--discover nav-core/src/lib.rs --discover nav-app/src/lib.rs`。该模式只在指定文件内查找声明和引用，结果标为提示。需要 Rust 导航时请对选定的行段单独运行。

涉及状态转换或跨需求归属时，先写出预期和反例，再按风险选择属性测试或定向变异。MCC 自身的生成测试会检查漏答、过期答复、依赖图和示例归属。四项故障探针检查旧计划批准失效、完成证据、未决问题和跨需求引用。它们沿用现有 CI 作业，其他项目按自己的工具和规则验证。

## 离线评测与技能对照

运行 `bash evals/run_ci.sh mock` 需要 Promptfoo 和 Python。离线组要求四题的正负样本逐一配对，不能用执行崩溃充当负样本。题目和固定评分规则在 [evals](evals/) 中，检查 CSV 和日志行为、指定源码的审查证据及 Spec Kit 原文。固定样题只覆盖约定的表达，无法保证任意自然语言语义正确。

手动触发的 A/B 组比较 Codex 加载 MCC 技能前后的表现，不含完整 Guard。两组使用相同的 Codex 命名权限配置，只允许写入本题工作目录，并分别验证评分材料不可读。Spec Kit 桥接脚本复制到临时目录，评分器从仓库读取原始规格。先验证两组任务和试次匹配，按题计算试次均值再等权汇总。重复运行使用从 0 开始的 repeatIndex，缺失、重复、执行异常或均值退化会阻塞。真实模型评测和 Desktop 实测需要单独报告。

用 `python3 scripts/evaluate_history.py --calibrate` 回放三个真实工程任务。见[历史任务与候选对照](docs/validation/engineering-history.md)。校准能验证评分方法，使用独立的评测网关和干净的受测检出，运行 `python3 -B -m evals.collect_history /tmp/new-private-results --commit "$(git rev-parse HEAD)"` 收集真实配对候选。

仓库的 `adapters/codex` 仅用于独立协议试验。带 `method` 的通知保留为 `server_notification`，具名的 `type=item.completed` 命令事件才可关联快照。假服务初始化不能验证真实 Desktop 回合。适配器不随默认安装发布，避免它和 Guard 同时负责状态变化。

## 会话开关

在已启用并信任 Guard hooks 的仓库会话里，单独发送一条消息，等待状态确认。

| 消息 | 效果 |
| --- | --- |
| 不使用 MCC 或 关闭 MCC | 停止强制规划、审批、隔离工作树、审查、验收和自动恢复 |
| 启动 MCC 或 启用 MCC | 恢复工作流，未完成任务从规划重新开始 |
| MCC 状态 | 查询当前开关 |

MCC 不区分大小写，可省略间隔，例如“不使用mcc”。发送时不要加引号、代码标记或其他任务。新会话（含新 ID 的分支）默认开启，恢复同一会话 ID 保留设置。关闭会使当前审批和检查失效，不代表通过验收。技能和 MCP 仍可按需使用，项目规则、RTK 和原生权限照常生效。未收到 Guard 确认时不要假定已经关闭。

**给 Codex 补上一套从需求到验收的工程工作流，让它写代码时有计划、有检查，也有修复闭环。**

这是一个个人维护的 Codex 配置项目，适用于 Codex CLI，并提供 Desktop 的接入与验收说明。它把需求澄清、隔离开发、测试、独立审查和修复复验整理成可复用的技能，配上一个轻量的质量工具服务。

我希望解决的问题很直接：使用 AI 开发时，代码能运行只是第一步，还要弄清楚需求有没有理解对、改动有没有越界、测试是否有效，以及“完成了”的判断有没有依据。

## 有什么用

它主要帮助 Codex 做好这些事：

- **先弄清楚要做什么**：区分用户原话、模型的解释和未经确认的假设，把需求变成可观察的验收条件。
- **先计划，再动手**：明确修改范围、实现步骤、风险和测试方式，并检查计划是否遗漏关键问题。
- **在隔离工作区开发**：仅复用归属当前会话的 Codex 原生工作树。新建或交接由 Codex 按 Worktree root 设置选址。不可用、被拒绝或取消时停止，不自行运行 git worktree add 或改用临时目录。升级不搬移旧树或清理未提交修改，旧绑定仅沿用至原任务结束。
- **按工程实际方式验证**：沿用项目自己的构建、测试和 CI，关注失败、边界、恢复等情况。
- **让另一个上下文检查结果**：独立审查源码、测试和原始执行记录，发现问题后交回原实施者修复，再复验。
- **保留可核对的依据**：关联需求、任务、验收和测试结果，识别旧源码对应的过期证据。

适合经常让 Codex 开发功能、修复问题、重构代码，或者维护多个语言工程的人。简单问答和小范围阅读仍按任务需要处理。

## 支持哪些工程

整体工作流面向多语言工程，目前重点补充了 Python、C/C++ 和 Rust 的验证方式。

| 工程 | 已有支持 |
| --- | --- |
| Python | 项目原生测试、静态 import 边界检查，以及配置自身的回归测试 |
| C/C++ | 工具链与构建配置识别、CMake/CTest、Debug/Release、按风险选择的 sanitizer 检查，以及 CMake target 依赖边界 |
| Rust | rust-analyzer 只读语义导航，Cargo 与 nextest 验收证据，feature/target 选择、crate 依赖边界及编译诊断参考 |
| 其他语言 | 使用项目已有的构建、测试和静态分析工具，按实际能力选择检查 |

另外提供需求变更追溯、逐项测试结果关联、属性测试与变异测试的选择指南，以及真实 Codex 编码评测脚本。依赖图检查有明确范围：crate 或构建 target 的检查，不能代替所有模块、调用关系和接口兼容性检查。

## 用到了哪些依赖

基础组件包括 **Python 3.11+、Git、Codex 和 OpenCodeReview CLI（OCR）**。运行安装前需准备 Python、Git 和已登录的 Codex，安装器会自动准备并校验 OCR。本项目使用 Python 标准库，普通安装无需额外安装 Python 包。

| 依赖或工具 | 用来做什么 | 是否必须 |
| --- | --- | --- |
| Codex | 执行开发、调用工具和开展审查 | 必须 |
| Git | 源码管理和 worktree 隔离。OCR delegate 需要 Git 2.41+ | 必须 |
| Python 3.11+ | 运行安装器、内置质量服务和辅助脚本 | 必须 |
| OpenCodeReview CLI（OCR）v1.14.10 | 提供变更文件清单和审查规则 | 必须，自动安装到 MyCodexConfig 的运行目录 |
| Context7 MCP | 查询第三方库的文档 | 可选，默认配置，可在安装时关闭 |
| BMAD 审查资料 | 提供独立审查的检查视角 | 固定版本资料随仓库附带，已适配 Codex |
| ast-grep | 对已定位的代码做语法结构搜索 | 可选，需自行准备可执行文件 |
| 编译器、CMake、Cargo 等 | 构建和验证相应语言工程 | 按项目需要自行准备 |
| Hypothesis、PyYAML 等开发依赖 | 运行本配置的部分开发检查 | 按需安装，见 `requirements-dev.txt` |

已有的 Superpowers、GrillMe、RTK 可以按需配合使用，本安装器不负责安装这些插件。内置的 `quality` MCP 由本项目维护，负责项目登记、提供审查资源及可选的结构化门禁。

独立代码审查和复审默认尝试 OpenCodeReview delegate。Guard 在代码审查请求阶段自动收集 OCR 上下文，普通独立审查由 reviewer 主动调用。Codex reviewer 以原生 Git、源码、测试和验收证据完成审查，并报告 OCR 执行中的限制。详见 [OCR delegate 接入说明](skills/codex-quality-review/references/ocr-delegate.md)。

## 怎么开始用

确认 Python 版本不低于 3.11，且 Codex 已完成登录，然后执行：

```sh
git clone https://github.com/zongxin1993/MyCodexConfig.git
cd MyCodexConfig
python3 install.py
```

如果系统的 `python3` 较旧，可以换成本机的 `python3.12` 等可用版本。安装后需要保留该 Python，因为质量服务会使用它启动。

安装器会先备份，再安装技能和独立运行目录，更新本包管理的配置部分。你的模型、provider、登录信息和已有 hooks 会保留。重复安装无变化时返回 `UNCHANGED`。

已启用工作流守卫时，安装结果中的 `release` 是质量服务运行目录，`guard_release` 是 Hook 实际调用的目录。仅升级质量工具等无关内容时，安装器校验原运行包并保留原 Hook 命令。两个目录可能不同，请保留两者，按原生回执给出的路径读取规程并调用 Guard。新任务仍须重新完成 GrillMe。

首次启用或 Guard 代码、依赖、解释器路径及 Hook 定义变化后，请在 Codex 中审阅相关 Hook。安装器不会授予信任，也不会恢复已失效的信任。若 Codex 显示 `modified`，请先核对命令和运行包，再决定是否信任。验证时请新建会话检查原生回执。若旧包损坏，请核实来源并恢复原版后重试。

OCR 自动安装支持 macOS 和 Linux 的 x86-64、arm64。安装器优先复用已通过 SHA-256 校验的 OCR，缺少时从官方发布下载对应平台的资产。成功结果的 `ocr.path` 给出可执行文件位置。离线初装可传入匹配当前平台的官方发布文件。OCR 下载、校验或启动失败时，安装返回 `BLOCKED`，原配置继续可用。 [OCR 官方发布文件](https://github.com/alibaba/open-code-review/releases/tag/v1.14.10)

```sh
python3 install.py --ocr-binary /path/to/downloaded-ocr
```

macOS 上，`install.py` 会在配置安装后补齐 Rust 开发环境。也可以单独运行：

```sh
python3 setup_macos_rust.py
```

脚本复用已有的 Xcode 或 Command Line Tools、rustup 和 cargo-nextest，在现有默认工具链上补齐缺失的 Cargo、rustc、rustfmt、Clippy、rust-analyzer 和 rust-src。只有 rustup 尚未配置默认工具链时才会设为 stable。通过 `rustup toolchain link` 接入的自定义工具链由其提供方管理组件。缺少 cargo-nextest 时会从官方下载安装 0.9 系列的预编译版本。

如果 Apple 弹出 Command Line Tools 安装窗口，完成安装后再运行一次。安装器在 JSON 的 `rust_environment` 中报告补全结果，即使 Codex 配置返回 `UNCHANGED` 也会重试。独立脚本在补全失败或等待 Apple 安装时返回非零退出码。若结果包含 `path_hint`，在当前 shell 执行该命令即可使用 Cargo 目录下的工具。

可以用 `python3 install.py --without-rust` 跳过 Rust 环境补全。OCR 仍随 Codex 配置安装。

默认配置的 Context7 需要单独授权：

```sh
codex mcp login context7
```

暂时不用文档查询服务，可以安装为：

```sh
python3 install.py --without-context7
```

安装完成后，打开一个新的 Codex 会话，在你的项目中直接提出需求，例如：

> 为这个工程增加 CSV 导入。先确认异常和重复数据如何处理，再给出计划和验收条件；确认后实施、测试，并进行独立审查和修复复验。

也可以明确要求“使用 `codex-workflow`”。过程中应看到阶段、工作目录、检查结果和缺失证据。技能选择和 MCP 是否可用，需要以当前会话实际调用为准。

## 按需读取 ECC 指南

- 规划新增外部依赖或第三方 MCP 时，先检查项目已有实现与标准库。仍需外部选型时，`codex-quality-planning` 通过现有 Quality MCP 读取 `ecc/search-first.md`。
- 在新会话输入“只读复盘上次工作树切换修复失败的经过”，可通过 `codex-workflow` 读取 `ecc/brownfield-retrospective.md`。用“只读复盘”开头，Guard 会按现有只读规则处理这轮提问。相同故障有证据表明再次发生时，也可在交付后按需复盘。

发行包随附这两份固定版本的 Markdown。现有 Quality MCP 提供读取入口。来源、校准评测及独立 Desktop 验收见[工程适配器说明](docs/engineering-adapters.md#ecc-guides-and-intent-calibration)。

## Rust 语义导航与验收证据

- **语义导航**支持已保存 Rust 源文件中的定义、引用和 trait 实现查询。使用 `codex-rust-workflow`，明确工作区、工具链、target 和 features。导航使用离线的只读工作区并禁用 build scripts 和 proc macros。
- **Cargo 证据**从项目批准的命令采集真实退出状态、编译诊断及其主位置。**nextest 证据**使用项目的 profile 和必跑用例清单，把测试身份、原始输出、JUnit 和本次源码快照绑定起来。通过的用例可导出 manifest，用于验收追溯。
- **工具按需准备。** Rust 导航需要兼容的 rust-analyzer 工具链及可用的系统隔离机制。macOS 使用 Seatbelt，Linux 使用 bubblewrap。macOS Desktop 的外层沙箱若阻止启动 Seatbelt，可通过宿主的正式审批入口单独重试导航命令，候选工具仍执行只读隔离和能力探测。逐用例证据需要 cargo-nextest。

入口和项目配置见 [Rust 工作流技能](skills/codex-rust-workflow/SKILL.md)，可运行样例见 [Rust 验收 fixture](examples/rust-navigation-evidence)。

## 可以达到什么效果

这套配置希望让 AI 开发过程更容易检查：需求和实现之间有对应关系，代码经过项目原生验证，审查问题能追踪到修复，交付时能说清楚做了什么、检查了什么、还缺什么。

项目自身已运行 Python 回归测试、真实 C++/Rust 编译和行为检查，以及 Python/C++/Rust 的真实 Codex 实施—独立审查—修复闭环。具体环境、结果和限制保存在验收记录中。

Rust 新入口已在 macOS Desktop 的独立会话中验证。真实 rust-analyzer 返回了预期定义位置，两个 nextest 必跑用例通过，原始回执可重新校验。独立 CLI 宿主验收尚待完成。Linux CI 结果以 GitHub Actions 运行记录为准。

它仍然依赖模型能力、工具权限和测试设计。通过示例或一次模型评测，不代表所有业务工程都正确。可选 hooks 也需要宿主实际支持并信任后才能发挥作用；worktree 和流程提示不能代替操作系统沙箱。Desktop、其他平台和不同工具链需要各自验证。

## 进一步了解

- [工程适配器说明](docs/engineering-adapters.md)：需求追溯、架构检查与真实编码评测的具体用法。
- [验证工具选择](skills/codex-execution/references/verification.md)：按风险选择属性、变异、静态分析等检查。
- [可选工作流守卫](skills/codex-workflow/references/guard.md)：hooks、批准与修复复验协议。
- [Desktop 验收](docs/validation/desktop-acceptance.md)：单独确认 Desktop 的实际能力。
- [最新验收记录](docs/validation/2026-12-01-vnext.md)：已执行的测试、独立审查及尚未覆盖的范围。
