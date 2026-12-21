# Mandatory GrillMe

If a development request was not recognized in an idle or verified session, ask the user to begin with `新任务：` or `New task:`. Covered writes and unclassified shell commands are blocked until a task starts. Use simple read commands for investigation.

For every substantive development task with MCC on, investigate the user's exact request, existing decisions, repository rules and source before planning. Use this bundled procedure independently of external skills. Analyze scope, constraints, non-goals, acceptance and failure boundaries. Present the result to the user even if nothing remains ambiguous. Without trusted hooks do the same analysis in conversation and report enforcement unverified.

## Example Mapping

For a rule with competing interpretations, start with the source and an example whose observable result differs between them. Include an invariant such as keeping the original receipt. Investigate existing policy first. Ask a question only if the distinction affects the task and remains unresolved. Keep one record. Reuse the same IDs in the plan and the review.

Native projects can add a `rules` array to the existing analysis when useful. Each entry has a unique ID, a source from `sources`, a statement, and examples with IDs local to the rule. Optional `questions` reference actual Q IDs from this record. Optional `invariants` list preserved behavior. With no unresolved questions keep the clear-case route. Existing records need no additional fields.

    {"id":"R-replay","source":"Retry policy §2","statement":"Replay identical requests","invariants":["Charge once"],"questions":["Q1"],"examples":[{"id":"same","kind":"positive","given":"K stored A","when":"Submit K and A","then":"Return the original receipt"}]}

In this example Q1 asks about K with a different payload. After a direct decision add a distinguishing example for that input using the actual outcome. Never assume rejection or overwrite. Question status comes only from the existing rounds. Use positive, negative or boundary as the example kind. In portable projects keep examples in the requirement's clarification and refer to their IDs during analysis. Avoid copying the same examples into two files.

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
