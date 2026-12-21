// Promptfoo provider: runs a real `codex exec` against a fixture workspace.
// config.variant: 'mcc' (skills installed) | 'baseline' (empty skills home).
// config.mock: true routes to evals/mock_agent.py for the offline CI lane.
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function codexHome(variant) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "mcc-eval-home-"));
  fs.mkdirSync(path.join(home, "skills"), { recursive: true });
  const model = process.env.EVAL_MODEL || "qwen3.8-flash-next";
  const base = process.env.EVAL_BASE_URL || "http://127.0.0.1:4000/v1";
  const config = [
    `model = ${JSON.stringify(model)}`,
    `model_provider = "evalbridge"`,
    `model_context_window = 131072`,
    `approval_policy = "never"`,
    `sandbox_mode = "workspace-write"`,
    "",
    "[sandbox_workspace_write]",
    "exclude_slash_tmp = true",
    "exclude_tmpdir_env_var = true",
    "",
    `[model_providers.evalbridge]`,
    `name = "evalbridge"`,
    `base_url = ${JSON.stringify(base)}`,
    `env_key = "EVAL_BRIDGE_KEY"`,
    `wire_api = "responses"`,
    "",
  ].join("\n");
  fs.writeFileSync(path.join(home, "config.toml"), config);
  if (variant === "mcc") {
    fs.cpSync(path.join(REPO, "skills"), path.join(home, "skills"), { recursive: true });
  }
  return home;
}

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
      const home = codexHome(variant);
      const env = { ...process.env, CODEX_HOME: home, PWD: work };
      delete env.MCC_REPO;
      try {
        finalMessage = execFileSync(
          process.env.EVAL_CODEX_BIN || "codex",
          ["exec", "--skip-git-repo-check", "--sandbox", "workspace-write", "--", prompt],
          {
            cwd: work,
            env,
            encoding: "utf8",
            timeout: Number(process.env.EVAL_TASK_TIMEOUT_MS || 600000),
            maxBuffer: 32 * 1024 * 1024,
          }
        );
      } catch (error) {
        return {
          error: "Codex execution failed: " + (error.code || error.signal || error.status || "unknown"),
          metadata: { task, variant },
        };
      } finally {
        fs.rmSync(home, { recursive: true, force: true });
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
      metadata: { task, variant },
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
