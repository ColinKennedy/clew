import { createHash } from "node:crypto";
import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

export default class ClewProvider {
  constructor({ id, config }) {
    this.name = id ?? "clewkit";
    this.config = config;
  }

  id() {
    return this.name;
  }

  async callApi(prompt, context) {
    // `hook` is the MODULE:ATTR agent hook given to `clew evaluate --agent`. `agent` and `model` are
    // opaque labels chosen by the host: they are recorded on the results (`--label agent=...`,
    // `--model ...`) and handed to the hook as host-prefixed AGENT / MODEL (and CLEW_LABEL_*).
    const { cwd, cases, scenarios, index, hook, agent, model, level = 1 } = this.config;
    const promptId = createHash("sha256").update(prompt).digest("hex").slice(0, 16);
    const wanted = context?.vars?.case;
    // A host can supply its own scenario adapter command. promptfoo owns the prompt
    // and provider choice, while clewkit expands the remaining named settings.
    if (this.config.matrixCommand) {
      const { matrixCommand, weights, thresholds, guidance } = this.config;
      const [program, ...args] = matrixCommand;
      const scratch = await mkdtemp(join(tmpdir(), "clew-matrix-"));
      try {
        const spec = join(scratch, "input.json");
        await writeFile(spec, JSON.stringify({ prompts: { [promptId]: prompt }, weights, thresholds }));
        args.push("--matrix", spec, "--output", scratch);
        if (agent) args.push("--models", model ? agent + ":" + model : agent);
        else {
          args.push("--live");
          if (model) args.push("--model", model);
        }
        if (wanted) args.push("--case", wanted);
        if (index) args.push("--index", index);
        if (guidance) args.push("--guidance", ...[guidance].flat());
        try {
          await run(program, args, { cwd, timeout: 600_000 });
        } catch (error) {
          if (error.code !== 1) throw error;
          // A completed matrix can exit 1 on a failed grade or an agent error.
          await readFile(join(scratch, "matrix.json")).catch(() => { throw error; });
        }
        const rows = JSON.parse(await readFile(join(scratch, "matrix.json"), "utf8"));
        return { output: rows.map(({ case: name, label, guidance, repeat, expected, actual,
          distance, grade, error, duration_seconds }) => ({ name, label, guidance, repeat, expected, actual,
          distance, grade, error, duration_seconds })) };
      } catch (error) {
        return { error: error.stderr || error.message };
      } finally {
        await rm(scratch, { recursive: true, force: true });
      }
    }
    const hookSpec = hook ?? agent;
    const prefix = this.config.envPrefix ?? hookSpec.split(/[.:]/)[0].toUpperCase();
    const label = hook ? agent : undefined;
    const scratch = await mkdtemp(join(tmpdir(), "clew-promptfoo-"));
    const output = join(scratch, "results.json");
    const args = [
      "run", "clew", "evaluate", cases, scenarios, "--index", index,
      "--agent", hookSpec, "--levels", String(level), "--output", output,
    ];
    args.push("--label", "prompt=" + promptId);
    if (wanted) args.push("--case", wanted);
    if (label) args.push("--label", `agent=${label}`);
    if (model) args.push("--model", model);
    try {
      await run("uv", args, {
        cwd,
        env: {
          ...process.env,
          [`${prefix}_EVALUATION_PROMPT`]: prompt,
          [`${prefix}_CLEW_INDEX`]: index,
          ...(label ? { [`${prefix}_AGENT`]: label } : {}),
          ...(model ? { [`${prefix}_MODEL`]: model } : {}),
        },
        timeout: 600_000,
      });
      const results = JSON.parse(await readFile(output, "utf8"));
      const casesToScore = wanted ? results.filter((row) => row.case === wanted) : results;
      if (casesToScore.length === 0) return { error: "Unknown fixture: " + wanted };
      return { output: casesToScore.map(({ case: name, actual, distance }) => ({ name, actual, distance })) };
    } catch (error) {
      return { error: error.stderr || error.message };
    } finally {
      await rm(scratch, { recursive: true, force: true });
    }
  }
}
