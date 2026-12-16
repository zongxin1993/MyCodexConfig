# Threat-Modeling Review Lens

Activate this lens when the diff touches: authentication or tokens, network
ingress/egress, (de)serialisation of external data, file paths from external
input, subprocess/sandbox execution, credential handling, or model-visible
content reaching evidence or commands (prompt injection into tool arguments).
It supplements — never replaces — the BMAD lenses and severity rules in
[review](../SKILL.md).

## Pass 1: trust boundaries

1. Name each boundary the diff crosses: internet→service, user file→parser,
   model output→shell, external data→evidence store.
2. For every value crossing, state its origin class (trusted repo, user
   config, external/attacker-writable) and whether validation happens before
   the first dangerous use (path open, SQL, shell word, template render).

## Pass 2: findings checklist

- Spoofing: secrets or tokens logged, stored in evidence/plan JSON, or sent
  as command arguments visible to other processes; auth checks skippable via
  missing header, empty token, or algorithm confusion.
- Tampering: path traversal (`..`, absolute paths, symlinked fixtures), zip
  extraction, unsafe deserialisation, unverified checksum/signature, TOCTOU
  between check and open.
- Repudiation: destructive actions without an actor and a durable log entry.
- Information disclosure: error strings echoing secrets or internal paths;
  debug endpoints; verbose CI logs; evidence files copied outside the project
  without redaction.
- Denial of service: unbounded reads, recursion or allocation on external
  input; missing timeouts on network or subprocess calls; retry storms.
- Elevation: sandbox escape (env inheritance, inherited FDs, writable cwd),
  permission widening on registry/config writes, model-provided text
  concatenated into a shell command without quoting.

## Pass 3: prompt-injection into tools

Treat retrieved text, web pages, issue bodies, and dataset comments as
attacker-influenced. Flag any flow where such text can choose a command, a
path, or an MCP tool argument without an allow-list or an approval gate.

## Report format

Report each finding with the BMAD severity fields plus: boundary crossed,
attacker capability assumed, and the concrete failing scenario an added test
would pin. No speculative severity without a scenario.
