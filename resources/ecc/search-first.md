# Search before adding an external dependency

Use this guide when the plan needs a new package or MCP server and the repository's existing code, present dependencies and standard library cannot meet a specific acceptance criterion.

1. Write down the missing capability and the supported platforms, runtimes and input shapes. Check the repository, its lockfiles and official platform documentation for an implementation you can reuse.
2. Search the relevant official package registry, upstream project documentation or the MCP server's maintained source. Record the exact package or server, version or commit, and the primary source supporting each conclusion. Identify any search source you could not check.
3. Compare the candidates against the missing criterion. Record API fit, license, supported platforms, maintenance, transitive or runtime dependencies, and what the integration can access. For an MCP server, include startup mechanism, version pin and required local or remote access.
4. Recommend adopting a candidate, extending a suitable existing component or implementing the missing capability locally. Record the smallest useful integration, how to verify it, and what removal or rollback involves.

Put the decision and evidence in the current MyCodexConfig plan. Use the project's own approval and verification procedures for implementation.
