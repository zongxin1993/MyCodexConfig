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

## 收集对照

导出目录必须是仓库外的新路径。`tasks.json` 包含三道题的要求、可改文件及起点和判据摘要。每次使用起点的独立副本，将可改范围和任务要求交给执行者。保留首次交付和每次修复的完整目录。禁止改动受保护的模块或增加文件。保持题面、源码、模型及推理设置、权限、时间预算一致。按试次轮换组别次序，独立保存实际配置和原始会话记录。不要在候选目录中放置密钥、会话或测试结果。

由协调者在仓库外准备清单。顶层包含 `repeat`（1 到 5）、`settings` 和 `trials`。`settings` 由模型配置标识 `model`、权限标识 `permissions` 和正数预算 `budget` 组成，比较前约定统一单位。每题每次都包含 `native`、`p0` 和 `p1`。下面是一条试次的格式，实际使用时将 identity 替换为 tasks.json 对应题目的整个 identity 对象。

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
