# 历史任务与候选对照

在有完整 MCC 历史的本机仓库运行下列命令。需要 Python 3.11 以上、Git 和符号链接支持。安装包里的同名脚本需另传 `--repo /path/to/MyCodexConfig`，指向可信的完整本地仓库。脚本不会补拉历史、启动模型、读取 Codex 凭据或更改原仓库。

```sh
python3 scripts/evaluate_history.py --calibrate
python3 scripts/evaluate_history.py --export /tmp/mcc-starts
python3 scripts/evaluate_history.py --compare /tmp/mcc-run/manifest.json
```

## 读懂校准

| 任务 | 预期失败转成功 | 始终通过 |
|---|---|---|
| alias | 通过符号链接工作区识别变更节点和公共接口 | 普通目录的结果 |
| guard | 带空格的解释器、参数换序、等号赋值、转义空格 | 原参数顺序及拒绝跨会话、额外命令和写入 |
| symbols | 为变更文件添加从零开始的位置及符号清单 | 原有接口及变更节点清单 |

按固定 Git 对象提取原始模块，在临时目录中只替换允许改动的文件。报告题回放 Git 命令的已有输出与 Cargo 元数据，运行真实 Python 报告入口和文件读取。Guard 题调用实际判定函数。父进程对照独立预期逐项判分。alias 还运行另一种等价修复。只在三项校准都符合预期时输出 CALIBRATED。缺少对象、缺少观测、进程异常和断言没有执行都会阻断。日常单元测试不需要旧提交。

## 用指定主线收集候选

在独立检出核对 `git rev-parse HEAD` 和远端 master 的完整 SHA。需要完整 Git 历史、支持命名权限的 Codex CLI、独立授权的 Responses 网关，以及评分沙箱。通过临时进程环境提供 `EVAL_BASE_URL`、`EVAL_BRIDGE_KEY` 和 `EVAL_MODEL`，不要将密钥放入参数、报告或版本库。在仓库外使用新的私有输出目录。

```sh
python3 -B -m evals.collect_history /tmp/new-private-results --commit "$(git rev-parse HEAD)"
python3 -B scripts/evaluate_history.py --compare /tmp/new-private-results/manifest.json
```

采集器只在源码仓库提供。它先校准，再交替运行每题每组 3 次，每次 900 秒。模型只获得公开要求和允许文件名，B 组额外安装当前检出的技能。每次在临时 HOME 和工作目录调用 Codex，自带沙箱先探测本题可写且评分器与受保护文件不可读，工具环境不继承密钥。关闭网页搜索、子代理与外部集成，启动前核对功能清单和 MCP 状态。成绩和修复资格共用同一次判据观测，独立重放另存并核对摘要和判定。遇到中断时检查 `blocked.json` 中的阶段、失败类型及已完成试次。每个首次补丁单独评分，只有断言未通过才允许再修一次，交付原文没有变动计为未交付。保存每次独立候选、会话标识、技能文件摘要、执行版本和判据结果。报告观察到的命令只能提供排查线索，不能证明技能生效。三题之外的成功率和整个 Guard 工作流仍需独立验证。

四道能力题另用 `bash evals/run_ci.sh ab`，需要 Promptfoo。设置 `EVAL_TASK_TIMEOUT_MS=900000` 可选择 900 秒上限。运行器退出 100 时仍生成报告并保留失败。依赖缺失、权限测试失败或执行错误均需单独诊断。报告与工作目录请放在仓库外。

## 收集对照

导出目录必须是仓库外的新路径。`tasks.json` 包含三道题的要求、可改文件及起点和判据摘要。每次使用起点的独立副本，将可改范围和任务要求交给执行者。保留首次交付和每次修复的完整目录。禁止改动受保护的模块或增加文件。保持题面、源码、模型及推理设置、权限、时间预算一致。按试次轮换组别次序，独立保存实际配置和原始会话记录。不要在候选目录中放置密钥、会话或测试结果。

由协调者在仓库外准备清单。顶层包含 `repeat`（1 到 5）、`settings` 和 `trials`。`settings` 由模型配置标识 `model`、权限标识 `permissions` 和正数预算 `budget` 组成，比较前约定统一单位。旧格式每题每次都包含 `native`、`p0` 和 `p1`。如需两组对照，在顶层添加 `groups`，将两个组名分别映射到不同的 40 位小写提交 SHA，原生组固定为 `native` 对应 `plain`。每行须用 `revision` 重复本组对应值。对照优先以 native 为基线，其次以 master 为被测版本，其他组按名称排序。每次提交使用唯一候选目录。下面是一条试次的格式，实际使用时将 identity 替换为 tasks.json 对应题目的整个 identity 对象。

```json
{
  "task": "alias",
  "group": "p1",
  "trial": 0,
  "settings": {"model": "test-model/medium", "permissions": "workspace-write", "budget": 900},
  "identity": {"base": "...", "source": "...", "request": "...", "oracle": "..."},
  "delivered": true,
  "attempts": ["alias/p1/0/first", "alias/p1/0/repaired"],
  "seconds": 180,
  "interventions": 1,
  "cost_usd": null
}
```

试次编号从 0 开始。每个路径相对于清单目录，指向含 workflow 目录的完整候选副本。未交付必须记录 `delivered=false` 和空数组，两次成功率均按失败统计。耗时、人工干预和美元成本包含该试次的全部尝试。成本无可靠记录时填 null，汇总保持未知。执行者自报通过无效，所有候选均重新运行固定判据。元数据与来源声明只能检查一致性，无法证明外部模型确实使用了声明的配置或未见过答案。

比较前重跑校准。外部候选要求 macOS sandbox-exec 或支持用户命名空间的 Linux bubblewrap。沙箱不可用时阻断。仅在独立评测机运行已授权的本地候选。固定样本可被针对性适配，不能用于认证恶意提交。输出含原始观测、日志、退出码和摘要，应保存在私有目录。

每个试次最多提交 10 份候选。标准输出和标准错误仅供诊断，观测值由探针完成调用后通过独立管道回传。比较符号位置时，原有公共项仍保留从 1 开始的行号，新增的导航位置从 0 开始。

COMPARED 代表比较完成。先对同题的所有试次求均值，再按题等权。paired 中的 better、worse 和 same 统计任务数。以 `paired.p1-p0.first.by_task.guard` 为例，trials 按编号排列首次交付的逐次差值，1 表示改善，−1 表示退化，0 表示相同。此处的 better、worse 和 same 统计该题的试次数。报告区分首份和末份候选，保留修复次数和未交付。

中途运行失败会返回 BLOCKED，并保留已完成的试次和当前失败记录，无法生成有效对照汇总。三道题的离线校准不能证明生产交付成功率、完整 Guard 或 Desktop 工作流的效果。
