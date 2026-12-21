# Clarify observable requirements

Use this guide when a requirement is ambiguous or its expected result is not yet observable. Keep repository-native issue, spec, ADR and acceptance-test formats. The portable JSON shape below is optional and belongs only in portable contracts; it is not a reason to introduce contracts into a native project.

Start with the user's actual words and relevant repository authorities. Record each requirement's source precisely enough to revisit it (issue/comment, document section, code/API boundary, or discussion). Separate observed facts, user decisions and proposed assumptions. A source string or `status: confirmed` is a recorded assertion, not independent proof of confirmation; inspect the cited evidence. Never infer approval from these fields or ask again for a decision already authorized in the session.

For the uncertain behavior, use an EARS-inspired sentence: **While** preconditions hold, **when** a trigger occurs, the system **shall** produce an observable response. This is a writing aid, not a formal EARS parser. Name actors and inputs, units, scope, error outcomes and ownership where they affect acceptance. Avoid vague words such as “fast”, “valid” or “appropriate” without a measurable meaning and its source.

Map that statement to concrete examples: a normal case, a counterexample that must be rejected, and a boundary at the actual threshold. Include recovery or concurrency examples when relevant. Given states the setup, when the input/action, then the observable outcome. Derive expectations from the requirement and its evidence, independently of the implementation. If conditions interact, use a small decision table in the existing spec: one row per meaningful combination, with the expected outcome and source. Ask only about unresolved distinctions that materially change implementation or acceptance. Do not silently choose business policy.

## Optional portable clarification

Each requirement may contain `clarification`. Its fields are independently optional:

- `preconditions`: a nonempty array of nonblank strings.
- `trigger`, `response`: nonblank strings.
- `examples`: a nonempty array of exact objects with `id`, `kind` (`positive`, `negative`, `boundary`), `given`, `when`, `then`. Text is nonblank. Omit the array if no examples are needed for a trivial requirement.
- `assumptions`: an array of exact objects with `id`, nonblank `statement` and `source`, `status` (`confirmed`, `proposed`), and boolean `critical`. An empty array is allowed.

IDs follow `[A-Za-z][A-Za-z0-9_.-]*`. Example IDs and assumption IDs must each be unique within their requirement; separate requirements may reuse them. Unknown fields and malformed values are rejected. Existing v1 contracts without clarification remain valid. Any clarification edit changes the semantic contract ID and invalidates reviews bound to the previous ID; approval provenance remains separate.

An assumption is critical when choosing its answer differently could change scope, correctness or acceptance. A critical `proposed` assumption blocks validation even in pre-approval preparation (`approved=False`). Resolve it from actual evidence or a user decision and record that source before marking it `confirmed`. Do not make it noncritical merely to bypass the block. Noncritical proposals remain visible for review.

Example (within one requirement):

```json
{
  "clarification": {
    "preconditions": ["The integer endpoint is available"],
    "trigger": "A client submits a JSON value",
    "response": "Accept integer values; reject other JSON types",
    "examples": [
      {"id": "EX-positive", "kind": "positive", "given": "Endpoint ready", "when": "Submit 1", "then": "Accept 1"},
      {"id": "EX-negative", "kind": "negative", "given": "Endpoint ready", "when": "Submit a string", "then": "Reject the value"},
      {"id": "EX-boundary", "kind": "boundary", "given": "Endpoint ready", "when": "Submit 0", "then": "Accept 0"}
    ],
    "assumptions": [
      {"id": "AS-1", "statement": "Zero is allowed", "source": "Illustrative user decision; replace with actual evidence", "status": "confirmed", "critical": true}
    ]
  }
}
```

Review requirement-to-task-to-acceptance coverage and whether the examples distinguish the intended behavior from a plausible wrong implementation. Schema validation establishes shape and explicit blockers only. It does not parse natural language for correctness, prove that an example is complete, authenticate a cited source, or replace independent review and real tests.

## Task and example links

In a portable contract, each requirement is a rule. Use its source, clarification examples and assumptions. The installed example `examples/contract.mapped.json` demonstrates a shared lookup with two observable behaviors. Optional fields work as follows.

- Task `depends_on` lists prerequisite task IDs. Order in the file is immaterial. Cycles, duplicate links, self references and missing targets are rejected.
- Adding task `acceptance` enables explicit ownership across the plan. Reference every AC from at least one task. Each owner covers exactly its own requirements. A shared prerequisite can omit the field when downstream behavior checks cover its requirements.
- Adding AC `examples` enables explicit coverage of all declared examples. Reference local IDs from the AC's own requirement. Leave the field off an AC that needs no example. No duplicate IDs in a link list.

For example, use an existing policy to decide whether a different payload under a reused key is a conflict. Record the conflict example, a replay of the original payload and the preservation of the original receipt. Verify both behaviors through the service boundary. They can share the lookup dependency. An unresolved policy choice stays open until confirmed.

## Optional source and change report

Portable requirements also accept `original_source` with `reference`, exact `quote` and the SHA256 of its UTF-8 bytes; a distinct `intent` string; and `non_goals` / `forbidden_changes` arrays. These fields affect the existing semantic contract ID. The digest checks quote integrity, not authorship or approval. Keep native repository issue/spec formats authoritative.

From the runtime root, `python3 -m workflow.traceability --help` describes the read-only baseline/current report. It lists added, modified and removed requirement IDs and REQ→TASK→AC→lane links. A passing aggregate lane leaves individual AC coverage `UNVERIFIED`. Optional per-test mappings must match current run/source/receipts and original JSON test logs; `TEST_PASS` describes recorded test results, not the adequacy of their assertions or authorization of a requirement change. Independent intent review compares original wording and concrete examples against the interpretation, particularly for consequential ambiguity.
