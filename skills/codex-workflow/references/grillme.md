# Mandatory GrillMe

If a development request was not recognized in an idle or verified session, ask the user to begin with `新任务：` or `New task:`. Covered writes and unclassified shell commands are blocked until a task starts. Use simple read commands for investigation.

For every substantive development task with MCC on, investigate the user's exact request, existing decisions, repository rules and source before planning. Use this bundled procedure independently of external skills. Analyze scope, constraints, non-goals, acceptance and failure boundaries. Present the result to the user even if nothing remains ambiguous. Without trusted hooks do the same analysis in conversation and report enforcement unverified.

## Guard protocol

1. In an active task run a standalone `cat <absolute release path to this file>` from the Guard receipt. Use an ordinary local shell without a pipe. Check `status` for grill.task. If idle, request an explicit New task prompt. Bind the linked worktree. Use the receipt's interpreter, helper, session and state directory for every action.
2. Write a task-specific JSON file in docs/superpowers/plans or .quality inside that tree. Replace every example value. Never copy private messages into the repository. Register with `grill --root <tree> --file <path>`. Use the same file for revisions.

    {"task":"from status","goal":"preserve count","scope":"counter only","sources":["user request","counter.py:4"],"constraints":"no API change","acceptance":"increment 1 yields 2","failure":"reject negatives","rounds":[],"clear":"User specified both normal and error cases"}

3. If decisions remain, omit clear. Append a round with one stable ID per question. Include independent decisions together with recommendations and reasons. Reserve new IDs for dependent questions and corrections. Never ask about known facts.

    {"questions":[{"id":"Q1","question":"Timeout?","recommendation":"30s","reason":"Matches the caller"},{"id":"Q2","question":"Retry?","recommendation":"No","reason":"Caller retries"}]}

4. Register before asking. Give the user a copyable reply using the actual grill.waiting token, for example `答 0123456789 Q1=30s; Q2=?`. Separate answers by semicolon or newline. Omitted keys and ? remain OPEN. Ask only for concise non-sensitive decisions suitable for the planning file. If a decision contains private information, agree on a short non-sensitive label. Do not copy raw messages.
5. Wait for the direct answer. Read the receipt with status. Add receipt and answers to that round, with all IDs and the exact decision fragments. For the example use this answers object.

    {"Q1":{"status":"RESOLVED","decision":"30s"},"Q2":{"status":"OPEN"}}

   An explicit `Q2=DEFERRED 本次无影响 下期讨论` maps to status DEFERRED with decision `本次无影响 下期讨论`. The English prefix is no-impact. An explicit `Q2=NOT_APPLICABLE caller removed` maps to NOT_APPLICABLE with decision `caller removed`. Both exceptions require a reason. Verify the user's actual meaning before recording. If a decision is ambiguous or does not resolve the question, request clarification with the same token before closing. Guard checks linkage and structure. Independent review checks meaning, scope and omissions.
6. Register the updated file. If OPEN items remain, append a new round containing exactly those unchanged questions and IDs. Register, show its fresh token, and repeat. Keep completed rounds unchanged. Proceed to planning only when grill.complete is true and all material decisions are settled. Show the analysis, include the record path in the plan and give reviewers the decision evidence. Changes require renewed registration, approval and review. Restore damaged files from original records. For legacy round-level states, request a direct `新任务：<request>` or `New task: <request>`, read this guide again, and redo analysis under the new task ID. Never infer per-question resolutions from a legacy receipt.
