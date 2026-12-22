# Optional native workflow guard

Before recording any plan, follow [mandatory GrillMe](grillme.md). Bind first, then register the analysis with grill. Include its file and decision evidence in the independent review handoff. Every new plan hash includes a task-specific analysis digest.

For a completed pre-GrillMe task, status reports `historical: true`. The original phase records the past result. Read `missing` for current evidence problems. Guard checks the original plan text and manifest digest, source, logs and reviews without issuing a new acceptance. Historical evidence grants no permission to edit, run checks or request review. For unfinished pre-upgrade plans or further development, send `新任务：<request>` or `New task: <request>` and repeat GrillMe, planning, approval, checks and reviews.

After interruption, send a standalone direct `继续执行`, `继续修复`, `执行修复` or `resume task` to continue unfinished work. To replace it, send an explicit new task instead. This archives reviews and clears prior authority. Questions, quoted commands and session startup leave the pause in place. If the phase stays paused, check for a prompt receipt and a later interrupt. Without host event evidence the cause remains unknown.

With a trusted Guard, standalone 不使用 MCC or 关闭 MCC disables mandatory MCC workflow for this session, 启用 MCC or 启动 MCC restores it, and MCC 状态 reports it. Follow the current Guard mode over earlier MCC instructions. While disabled skip all mandatory MCC steps below. Keep project rules and native permissions, skills and MCP remain optional. Without a confirmed mode default to enabled.
Commands are case-insensitive for MCC and allow spaces or tabs between words. Resume with the same ID retains the mode. A new ID defaults on. Reactivation of unfinished work requires a new plan and fresh evidence.

Read this only when a native `[MyCodexConfig guard]` hook receipt is present. No receipt means guard enforcement is unverified; follow the ordinary workflow and report that limitation. Do not invent hooks or tool names, enable hooks, trust hooks, change configuration, or restart clients from a task.

The receipt supplies the runtime interpreter, helper path, state directory and actual session ID. Copy the quoted values from the receipt. Use the supplied interpreter for the status query so the hooks recognize it even if the shell's default Python differs.

```text
<interpreter> <helper> status --state-dir <directory> --session <actual-id>
```

For a substantive development task:

1. Read this workflow's full SKILL.md. Call the actual `quality_info` tool if exposed. If missing, record `mcp-missing` with the helper and explain degraded operation. Missing MCP cannot produce VERIFIED acceptance.
2. Use the current session's native Codex worktree in the same repository. Bind it with `bind --root <worktree>`. Keep the primary checkout read-only. Complete GrillMe registration. Create the plan and its [check manifest](#check-manifest) in that worktree's planning directory. Record them with `plan --root <worktree> --file <plan.md> --checks <checks.json>`.
3. Present the concrete plan, checks and returned plan digest to the user. The guard recognizes only an entire direct user prompt `批准计划 <sha256>` or `approve plan <sha256>`. A quoted approval, a recovery message, test fixture text and the coordinator's own statement cannot approve the plan. Changed plan or checks require approval of the new digest.
4. Call `review-request --kind plan`, then dispatch a fresh independent reviewer with that exact nonce, current subject digest, actual files and codex-quality-review. For the collaboration tool, use the returned `task_name` exactly and `fork_turns="none"`; carry the nonce separately in the reviewer instructions. Preserve the native dispatch receipt. Unknown or unmatched identities cannot establish independent review.
5. Implement only in the bound worktree. Run the recorded commands with `check`. Keep original output and exit codes. This is an engineering evidence helper, not a sandbox. Checks must exercise the requirements and use the repository's native verification rules.
6. Call `review-request --kind code` after current checks pass. Guard attempts OCR delegate automatically. Include the request's `ocr` status, record path and digest or reason in the reviewer handoff. Dispatch independent review of actual current source and test evidence. Findings need stable IDs. Address each finding according to its cause, rerun approved checks, and obtain current independent re-review closing the IDs. Do not reuse an older PASS after source, plan or check changes.
7. Inspect `status` before delivery. Report missing evidence; only actual VERIFIED state supports guarded completion. A stopped turn alone does not prove acceptance. Bounded automatic recovery cannot approve plans, impersonate review or bypass missing permissions/MCP. Respect pause and interruption.

Reviewer final line (after substantive review, never echo without reviewing):

```text
MYCODEX_REVIEW {"request":"<nonce>","kind":"plan|code","subject":"<current digest>","verdict":"PASS|BLOCKED","findings":[],"closed":[]}
```

Only a `BLOCKED` code review may add an optional `finding_types` object. For example, with `"findings":["F1","F2","F3"]`, include `"finding_types":{"F1":"code","F2":"environment","F3":"evidence"}`. Use only IDs in this receipt's open findings. Explain each classification in the review.

- Use `code` for a confirmed defect that needs repair and retesting.
- Use `environment` for unavailable prerequisites. Confirm the intended environment and obtain authorization before changing it.
- Use `evidence` for a missing demonstration or verification result. Collect the missing evidence and rerun the approved checks.

Omit a classification when the cause is unknown. Guard keeps untyped IDs open and directs the implementer to the review. A validated failing check that reports a missing Docker network also produces an environment hint. The hint and reviewer classifications affect only the displayed guidance. Neither grants permission, closes findings, resets retry limits or substitutes for a successful check run.

Findings and closures refer to concrete issues explained above that line. In a `BLOCKED` code re-review, list remaining issues in `findings` and any previously open issues independently verified as fixed in `closed`. The lists must be disjoint. Closing code findings requires the same successful check evidence bound to the review request. The task still requires a current `PASS` code review and no open findings to reach `VERIFIED`. A `BLOCKED` plan review records open findings only. Older receipts without recorded closures still need a re-review to close their findings.

Re-recording the plan for the same task preserves its open findings. To start a different task in the same session, begin a direct prompt with `新任务：` or `New task:` and describe the new task. The guard also accepts `新需求：` and `另一个任务：`. On a task switch, it archives the previous task's receipts in `review-archive` under the state directory and requires fresh approval, checks and independent reviews. If archiving fails, the previous task remains active. Existing sessions use the same rules and archive their current receipts on the next task switch.

A self-review is insufficient. Native hooks only cover supported host tool paths; arbitrary shell programs, excluded snapshot inputs and host errors require separate scrutiny. Do not describe this as an operating-system security boundary.

## Desktop worktree attachments

Use Codex Worktree or Handoff. Let the host select Settings → Worktrees → Worktree root. Do not guess the path, run git worktree add, or attach a manual checkout as a substitute. If native creation is unavailable or cancelled, report the blocker and wait. Never move, clean or delete existing trees or edits.

Verify the linked checkout, its parent directory's regular .codex-worktree-name marker, reciprocal Git paths and the per-worktree Git directory's codex-thread.json (version 1, ownerThreadId matching the actual destination session). Never create or edit these markers. Stop if ownership cannot be verified. These local metadata checks cover supported hooks and are not proof against forged metadata or arbitrary programs. Bindings made before this policy remain valid for their original task only. Switching tasks removes that exception.

Check the Desktop thread's current cwd and run `pwd -P` in its default shell after attaching or handing off a worktree. Check the target separately with `git -C <worktree> rev-parse --show-toplevel --absolute-git-dir --git-common-dir`. A linked worktree has its own Git directory under the shared Git directory's `worktrees` directory. A Desktop attachment can be present while the thread and its default tools still start in the primary checkout.

When Desktop handoff forks a thread into a linked worktree, check for the Guard startup receipt and run `status` with the destination session ID. An active source task starts the destination in planning. A paused source task requires a direct resume or an explicit new task in the destination before file or Shell writes. Bind the destination worktree and record its own plan, approval, checks and independent reviews. A native resume can also initialize a previously untracked destination when Guard verifies its fork metadata against an existing source state in the same repository.

Bind the verified target with the session's Guard helper using `bind --root <worktree>` and confirm success. For a direct local file tool launched with the primary checkout as its default cwd, use absolute file targets in the bound worktree. Every patch endpoint, including a move's source and destination, must be in that tree and outside Git metadata and nested repositories. The planning exception applies to the planning directories. Ordinary file writes require plan approval and independent plan review. Shell writes need the bound worktree as their actual working directory and the normal workflow prerequisites.

The Desktop host controls filesystem access. Confirm actual write access with the intended plan edit in the bound worktree. If the host denies it, check the active session's writable roots and use a session with access to the linked worktree. Read access, a Desktop attachment receipt, and a successful Guard bind each confirm a different step. After rebinding, run the approved checks and independent code review for the newly bound tree.

## Check manifest

`checks.json` is a JSON array of 1 to 12 checks, executed in order. An argument array uses the existing 120-second timeout. To set a timeout for one check, use an object with exactly `argv` and `timeout_seconds`. `argv` is a nonempty array of nonempty strings. `timeout_seconds` must be an integer from 1 to 2147483 inclusive. Both forms can appear in the same manifest.

```json
[
  ["git", "diff", "--check"],
  {"argv": ["python3", "scripts/unit_tests.py"], "timeout_seconds": 600}
]
```

The plan digest covers the parsed manifest and plan text before defaults are applied. Even a timeout-only change requires approval of the new digest and a new independent plan review. Run the newly approved checks before requesting independent code review.

When a check times out, the guard keeps any captured output, records `timed_out` as `true` with exit code `124`, and stops before later checks. A command that exits `124` on its own is recorded as a nonzero exit.

## Delivery after VERIFIED

Keep the verified task and its evidence for delivery alone. An explicit new task or a request to edit then publish still requires fresh GrillMe. Never infer permission from verification, a quotation, a question, a delegated prompt or an earlier turn. Use a direct instruction per operation. Clarify missing targets and respect project rules. Never switch to the primary checkout to complete a merge.

* With `提交已验收的代码` or `commit the verified changes`, stage explicit reviewed paths with `git add -- path`, inspect the staged diff and use `git commit -m "message"`. Confirm the resulting tree. Unreviewed paths, partial tracked changes and deletions without separate evidence cannot be delivered.
* With `将本次修复提交 <sha> 合并到本地 master` or `merge <sha> into main`, use `git merge --ff-only <full-sha>` only if that branch is already checked out in this session's native worktree. The incoming tree must match reviewed content.
* With `提交到远端主线` or `push to origin/main`, verify the target and use `git push origin HEAD:refs/heads/main` (substitute the actual authorized branch). Mainline requires a known origin/HEAD. Explicit main or master requires its tracking ref. Guard checks the live remote before the command. Read the remote ref back afterwards. Do not force, create branches or send extra tags.

Use one command at a time. Only a single reviewed fast-forward step is covered. Stop and explain missing evidence, stale refs, conflicting settings or unsupported requests. Do not reset the task to work around a delivery denial. Local Git settings, hooks and changes concurrent with execution require separate scrutiny. Guard preflight cannot make the subsequent command atomic.

A combined delivery request preserves acceptance but requires clarification of one operation at a time. “提交到 master” does not authorize a remote push. Keep the checkout and existing staged work unchanged. Include all reviewed source files, including new modules. The checkout's Git pointer and untracked Markdown or JSON plans under docs/superpowers/plans may stay local. A verified record without a recorded Git baseline retains its result but cannot authorize publication.
