# 修复大 Git 索引阻断 OCR 自动采集

## 需求与范围

OnlyAlpha 工作树的原生索引清单约 295 KB，目前在 OCR 启动前被 120,000 字节的输出上限拦截。修复 MyCodexConfig，使正常代码审查请求自动执行真实 OCR `delegate preview` 和 `delegate rule`。独立 reviewer、原生 Git 审查范围、检查与复审机制继续负责验收。

## 实施与验收

1. 在 `workflow/ocr_review.py` 对 `git ls-files --stage -z` 的原始字节流增量计算 SHA-256，保留命令退出码、总超时和诊断输出边界。继续比较采集前后的 Git HEAD 和索引摘要。OCR JSON 仍有独立的存储限额。如果真实 OnlyAlpha 预览本身触发限额，依据实测定位并保证可用预览和规则上下文，同时保持有界输出及原生审查覆盖。
2. 增加超过旧上限的多条目索引回归，校验完整摘要并证明能继续到 preview 和 rule。保留现有索引变化、错误回退、独立审查与复审回归。运行登记的全量单测和 diff 检查，随后独立复审。
3. 在隔离安装和临时 Guard 状态下，通过普通代码审查请求在实际 OnlyAlpha 工作树 `/Volumes/workspace/.codex/worktreee/be21/OnlyAlpha` 验证。目标工作树只读，核对审查前后源码、HEAD、暂存区一致。记录真实 OCR 子进程、两条命令的退出码、可用 JSON 和请求绑定。隔离状态仅验证自动触发，OnlyAlpha 原聊天的审批、测试证据和审查结论由其原流程管理。使用当前 MyCodexConfig 链接工作树交付修复。
