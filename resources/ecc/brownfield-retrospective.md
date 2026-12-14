# Retrospective for an existing feature

Use this guide for a user-requested retrospective or when evidence shows a problem has recurred. Limit the scope to the failing feature, the relevant callers and the environment that reproduced it.

1. Record the current revision, affected behavior and available evidence. Reconstruct the relevant sequence from logs, tests, changes or session receipts. Label each inference and any missing step.
2. Identify the gap that allowed the problem to recur. Tie each gap to an observed behavior or a concrete missing check. Explain the consequence and what would demonstrate that the gap is closed.
3. Propose the smallest durable change. Use a regression test for a behavior, an existing acceptance document for an environment-dependent procedure, or the project's decision record for a confirmed design choice. Identify the follow-up owner or task when work remains.
4. Recheck the same scope after an approved fix. Record which observations changed and which verification steps remain open.

For a Desktop worktree incident, correlate the attachment receipt, session working directory, Guard binding, and an actual write outcome before assigning the cause. Use the current project's review and approval rules for any proposed edit.
