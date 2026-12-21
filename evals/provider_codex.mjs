// Promptfoo provider: runs a real `codex exec` against a fixture workspace.
// config.variant: 'mcc' (skills installed) | 'baseline' (empty skills home).
// config.mock: true routes to evals/mock_agent.py for the offline CI lane.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

export class CodexAgentProvider {
  // promptfoo instantiates custom classes as new Class({id, config, env}).
  constructor(providerSpec = {}) {
    this.options = providerSpec && providerSpec.config ? providerSpec.config : providerSpec || {};
  }
  id() {
    return "codex-agent:" + (this.options.variant || "mock");
  }
  async callApi(prompt, context) {
    const task = (context.vars || {}).task;
    const variant = this.options.variant || "mock-bad";
    const work = fs.mkdtempSync(path.join(os.tmpdir(), "mcc-eval-work-"));
    fs.cpSync(path.join(REPO, "evals/fixtures", task), work, { recursive: true });
    let finalMessage = "";
    let elapsedMs = 0;
    let evidence = {};
    const started = Date.now();
    if (this.options.mock === true) {
      finalMessage = execFileSync(
        process.env.PROMPTFOO_PYTHON || "python3",
        [path.join(REPO, "evals/mock_agent.py"), task, variant, work],
        { encoding: "utf8" }
      );
    } else {
      if (task === "plan-speckit") {
        const bridge = "scripts/speckit_bridge.py";
        fs.mkdirSync(path.join(work, "scripts"), { recursive: true });
        fs.copyFileSync(path.join(REPO, bridge), path.join(work, bridge));
      }
      try {
        const timeout = Number(process.env.EVAL_TASK_TIMEOUT_MS || 600000);
        const output = execFileSync(
          process.env.PROMPTFOO_PYTHON || "python3",
          ["-B", path.join(REPO, "evals/isolated_codex.py"), work, variant, String(timeout / 1000)],
          { cwd: work, encoding: "utf8", input: prompt, timeout: timeout + 60000,
            maxBuffer: 32 * 1024 * 1024 }
        );
        const { message, ...details } = JSON.parse(output);
        finalMessage = message;
        evidence = details;
      } catch (error) {
        return {
          error: "Codex execution failed: " + (error.code || error.signal || error.status || "unknown"),
          metadata: { task, variant },
        };
      }
    }
    elapsedMs = Date.now() - started;
    return {
      output: JSON.stringify({
        task,
        variant,
        workspace: work,
        final_message: finalMessage.slice(-8000),
        elapsed_ms: elapsedMs,
      }),
      metadata: { task, variant, ...evidence },
    };
  }
}

export default CodexAgentProvider;

export class MockBadProvider extends CodexAgentProvider {
  constructor() {
    super({ variant: "mock-bad", mock: true });
  }
}

export class MockGoodProvider extends CodexAgentProvider {
  constructor() {
    super({ variant: "mock-good", mock: true });
  }
}

export class BaselineProvider extends CodexAgentProvider {
  constructor() {
    super({ variant: "baseline" });
  }
}

export class MccProvider extends CodexAgentProvider {
  constructor() {
    super({ variant: "mcc" });
  }
}
