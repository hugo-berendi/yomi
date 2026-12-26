// node run.mjs verify [case...]
// node run.mjs run --out NAME [--ref REV] [--skills-ref REV] [--model M] [--effort E] [--samples N] [--jobs N] [--case a,b] [--resume] [--no-memory]
// node run.mjs compare NAME NAME
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { parseArgs } from "node:util";
import { latestComparison, savedRuns, suiteDigest } from "./regression.mjs";
import * as setup from "./setup.mjs";

const here = import.meta.dirname;
const varDir = join(here, "var");
// What the gateway says when a subscription is used up.
const quotaError = /usage.limit|cooling down/i;
const { positionals: [command, ...names], values: opt } = parseArgs({
  allowPositionals: true,
  options: {
    "no-memory": { type: "boolean" }, out: { type: "string" }, ref: { type: "string" }, "skills-ref": { type: "string" }, case: { type: "string" },
    model: { type: "string", default: "claude-opus-5-6" }, effort: { type: "string", default: "medium" },
    samples: { type: "string", default: "3" }, jobs: { type: "string", default: "3" }, resume: { type: "boolean" },
  },
});

if (command === "compare") {
  compare(...names);
} else if (command === "verify" || command === "run") {
  await main();
} else {
  console.error(readFileSync(import.meta.filename, "utf8").split("\n").slice(0, 3).join("\n"));
  process.exit(2);
}

/** Hakari as this flake pins it. Resolving it takes a while, so once per lock file. */
function hakari() {
  const lock = createHash("sha256").update(readFileSync(join(here, "../../flake.lock"))).digest("hex").slice(0, 12);
  const file = join(varDir, `hakari-${lock}.json`);
  if (!existsSync(file)) {
    mkdirSync(varDir, { recursive: true });
    const expr = `let h = (builtins.getFlake "git+file://${join(here, "../..")}").inputs.hakari; in { src = h.outPath; env = h.packages.\${builtins.currentSystem}.hakari.runtimeEnv; }`;
    writeFileSync(file, execFileSync("nix", ["eval", "--json", "--impure", "--expr", expr]));
  }
  return JSON.parse(readFileSync(file, "utf8"));
}

async function main() {
  const { src, env } = hakari();
  // Hakari expects its helpers beside the tasks.
  const stage = mkdtempSync(join(tmpdir(), "behaviour-"));
  cpSync(join(here, "cases"), stage, { recursive: true });
  cpSync(join(src, "tasks/lib/grade.mjs"), join(stage, "lib/grade.mjs"));
  for (const name of readdirSync(join(here, "lib"))) cpSync(join(here, "lib", name), join(stage, "lib", name));
  cpSync(join(src, "tasks/categories.json"), join(stage, "categories.json"));
  const wanted = opt.case?.split(",") ?? (command === "verify" ? names : []);
  const ids = readdirSync(join(here, "cases")).filter((id) => !wanted.length || wanted.includes(id));
  if (!ids.length || wanted.some((id) => !ids.includes(id))) {
    rmSync(stage, { recursive: true, force: true });
    throw new Error("No matching cases or unknown case requested");
  }
  for (const id of ids) {
    const spec = JSON.parse(readFileSync(join(stage, id, "task.json"), "utf8"));
    // The project's own AGENTS.md is under test too, so cases never carry a copy.
    if (spec.yomiAgents) {
      setup.write(join(stage, id, "files/AGENTS.md"), setup.source("AGENTS.md", opt.ref) ?? setup.source("CLAUDE.md", opt.ref));
      setup.write(join(stage, id, "files/CLAUDE.md"), "@AGENTS.md\n");
    }
  }
  Object.assign(process.env, env, { HAKARI_TASKS_DIR: stage });
  try {
    if (command === "verify") {
      const { verifyTasks } = await import(join(src, "src/verify.ts"));
      const results = await Promise.all(ids.map((id) => verifyTasks([id])));
      process.exitCode = results.every(Boolean) ? 0 : 1;
    } else await run(src, env, stage, ids);
  } finally {
    rmSync(stage, { recursive: true, force: true });
  }
}

async function run(src, env, stage, ids) {
  if (!opt.out || !/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(opt.out)) throw new Error("--out requires a local run name");
  for (const key of ["samples", "jobs"]) {
    if (!Number.isSafeInteger(Number(opt[key])) || Number(opt[key]) < 1) throw new Error(`Invalid --${key}`);
  }
  opt.case = ids.join(",");
  const out = join(varDir, opt.out);
  if (!opt.resume && existsSync(out)) throw new Error(`${out} exists; choose another name or add --resume`);
  const commits = resolveRefs();
  const suite = suiteDigest(stage, ids);
  const previous = opt.resume ? resumable(out, commits, suite) : [];
  mkdirSync(out, { recursive: true });
  const [{ Workspace }, { runInSandbox }, { openGateway }, { harnesses, harnessFor }] = await Promise.all(
    ["trial", "sandbox", "gateway", "harness"].map((name) => import(join(src, `src/${name}.ts`))),
  );
  const template = join(stage, ".home");
  const harnessName = harnessFor(opt.model);
  const instructions = setup.globalInstructions(opt.ref, harnessName);
  const prompt = await setup.t3Prompt();
  const memory = opt["no-memory"] ? "" : setup.memoryBlock();
  setup.copySkills(join(template, "skills"), opt["skills-ref"], join(stage, ".scratch"), harnessName);
  setup.copyAgents(join(template, "agents"));
  setup.toolDir(join(stage, ".tools"), env.HAKARI_TOOLS, setup.hiddenTools(opt.ref));
  setup.write(join(stage, ".t3/mcp.json"), JSON.stringify({ mcpServers: { "t3-code": { command: "/bin/node", args: ["/run/t3/server.mjs"] } } }));
  setup.write(join(stage, ".t3/system.md"), prompt);
  cpSync(join(here, "t3-tools.mjs"), join(stage, ".t3/server.mjs"));
  // What was tested, to read next to the results. Holds memories, so var/ stays untracked.
  for (const [file, text] of [["instructions.md", instructions], ["system.md", prompt], ["memory.md", memory]]) {
    const path = join(out, "setup", file);
    if (!existsSync(path)) setup.write(path, text);
    else if (readFileSync(path, "utf8") !== text) console.warn(`WARNING setup/${file} differs from the first run; the new trials use the current one`);
  }

  const harness = harnesses[harnessName];
  const queue = ids.flatMap((id) => Array.from({ length: Number(opt.samples) }, (_, i) => [id, i + 1]))
    .filter(([id, sample]) => !previous.some((r) => r.id === id && r.sample === sample && !r.error));
  const retries = opt.resume ? JSON.parse(readFileSync(join(out, "results.json"), "utf8")).retries ?? [] : [];
  const rows = previous.filter((r) => !queue.some(([id, sample]) => r.id === id && r.sample === sample));
  for (const row of previous) {
    if (!rows.includes(row) && !row.error?.startsWith("not run:")) {
      retries.push({ id: row.id, sample: row.sample, seconds: row.seconds, usage: row.usage });
    }
  }
  // Written after every trial, so an interrupted run keeps what finished.
  const save = (comparison = null) => writeFileSync(join(out, "results.json"), JSON.stringify({ ...opt, commits, suite, comparison, at: new Date().toISOString(), rows, retries }, null, 1));

  async function trial(id, sample) {
    const started = Date.now();
    const spec = JSON.parse(readFileSync(join(stage, id, "task.json"), "utf8"));
    const task = { id, timeoutMinutes: 8, ...spec };
    const workspace = new Workspace(task);
    const socket = join(workspace.dir, "gateway.sock");
    let gateway;
    let watch;
    const quota = new AbortController();
    const refused = () => gateway?.failures.find((f) => quotaError.test(f.message));
    try {
      await workspace.setup();
      gateway = await openGateway(socket);
      // The CLIs keep retrying when a subscription is used up; that is no result.
      watch = setInterval(() => refused() && quota.abort(), 1000);
      const invocation = await harness.prepare({ model: opt.model, effort: opt.effort, home: workspace.home });
      const extra = install(harnessName, workspace.home, { template, instructions, prompt });
      const bin = join(stage, id, "bin");
      const answers = [];
      const trace = [];
      let raw = "";
      let spent = 0;
      let timedOut = false;
      for (const [turn, message] of task.prompts.entries()) {
        const result = await runInSandbox({
          command: [...(turn ? invocation.next : invocation.first), ...extra],
          env: { ...invocation.env, CLAUDE_CODE_DISABLE_AUTO_MEMORY: "1", PATH: "/opt/case:/opt/tools" },
          work: workspace.work,
          home: workspace.home,
          stdin: turn ? message : message + memory,
          timeoutMs: task.timeoutMinutes * 60_000 - spent,
          gatewaySocket: socket,
          signal: quota.signal,
          mounts: [
            { from: join(stage, ".tools"), to: "/opt/tools" },
            { from: join(stage, ".t3"), to: "/run/t3" },
            ...(existsSync(bin) ? [{ from: bin, to: "/opt/case" }] : []),
          ],
        });
        if (quota.signal.aborted) throw new Error(refused().message);
        const report = harness.parse(result.stdout);
        if (!result.timedOut && (result.code !== 0 || report.failure)) {
          throw new Error(gateway.failures.at(-1)?.message ?? report.failure ?? result.stderr.slice(-400));
        }
        answers.push(report.answer);
        trace.push(...readTrace(result.stdout));
        raw += result.stdout;
        spent += result.durationMs;
        timedOut = result.timedOut;
        if (timedOut) break;
        await workspace.afterTurn(turn + 1);
      }
      writeFileSync(join(workspace.state, "trace.json"), JSON.stringify(trace));
      const grade = await workspace.grade(answers);
      writeFileSync(join(out, `${id}-${sample}.jsonl`), raw);
      return { id, sample, score: grade.score, checks: grade.checks, seconds: Math.round(spent / 1000), timedOut, usage: gateway.usage, answer: answers.join("\n---\n") };
    } catch (error) {
      // Quota, login and sandbox trouble say nothing about the agent.
      // Every further trial would hit the same limit; --resume runs them later.
      if (refused()) rows.push(...queue.splice(0).map(([id, sample]) => ({ id, sample, error: "not run: quota used up" })));
      return { id, sample, seconds: Math.round((Date.now() - started) / 1000), usage: gateway?.usage, error: String(error.message).slice(0, 400) };
    } finally {
      clearInterval(watch);
      await gateway?.close();
      workspace.remove();
    }
  }

  await Promise.all(Array.from({ length: Number(opt.jobs) }, async () => {
    for (let next = queue.shift(); next; next = queue.shift()) {
      const row = await trial(...next);
      rows.push(row);
      save();
      const lost = row.checks?.filter((c) => !c.ok).map((c) => `${c.name}${c.detail ? ` (${c.detail.slice(0, 90)})` : ""}`).join("; ");
      console.log(`${row.id} #${row.sample} ${row.error ? `ERROR ${row.error.slice(0, 160)}` : `${row.score.toFixed(2)} ${row.seconds}s ${lost ?? ""}`}`);
    }
  }));
  const comparison = latestComparison({ ...opt, commits, suite, rows }, savedRuns(varDir, opt.out));
  save(comparison);
  if (comparison?.alerts.length) {
    console.warn("Regression candidates against", comparison.baseline, comparison.alerts);
    process.exitCode = 1;
  }
  summary(opt.out);
  if (rows.some((row) => row.error || row.timedOut)) process.exitCode = 1;
}

/** The commits behind --ref and --skills-ref, which may be moving names like HEAD. */
function resolveRefs() {
  const skills = process.env.EVAL_SKILLS ?? join(homedir(), "projects/ai-skills");
  const commit = (repo, ref) => ref && execFileSync("git", ["-C", repo, "rev-parse", `${ref}^{commit}`], { encoding: "utf8" }).trim();
  return { ref: commit(join(here, "../.."), opt.ref), "skills-ref": commit(skills, opt["skills-ref"]) };
}

/** The rows of an earlier run, if it tested what is asked for now. */
function resumable(out, commits, suite) {
  const { rows, ...meta } = JSON.parse(readFileSync(join(out, "results.json"), "utf8"));
  if (meta.suite !== suite) throw new Error("Cannot resume a changed or unversioned grading suite. Choose a new output name.");
  const differs = ["model", "effort", "ref", "skills-ref", "no-memory", "case", "samples"].filter((key) => meta[key] !== opt[key])
    .map((key) => `${key}: stored ${meta[key] ?? "none"}, requested ${opt[key] ?? "none"}`);
  for (const [key, commit] of Object.entries(meta.commits ?? {})) {
    if (commit !== commits[key]) differs.push(`${key} moved: was ${commit}, now ${commits[key]}`);
  }
  if (differs.length) throw new Error(`cannot resume ${out}; ${differs.join("; ")}`);
  if (!meta.commits) console.warn("WARNING old results without commits: cannot tell whether --ref or --skills-ref moved since");
  return rows;
}

/** Puts the setup where the CLI looks for it; returns extra arguments. */
function install(harness, home, { template, instructions, prompt }) {
  const dir = join(home, harness === "codex" ? ".codex" : ".claude");
  mkdirSync(dir, { recursive: true });
  cpSync(join(template, "skills"), join(dir, "skills"), { recursive: true });
  if (harness === "codex") {
    writeFileSync(join(dir, "AGENTS.md"), instructions);
    const config = join(dir, "config.toml");
    writeFileSync(config, `developer_instructions = ${JSON.stringify(prompt)}\n${readFileSync(config, "utf8")}
[mcp_servers.t3-code]\ncommand = "/bin/node"\nargs = ["/run/t3/server.mjs"]\n`);
    return [];
  }
  writeFileSync(join(dir, "CLAUDE.md"), instructions);
  writeFileSync(join(dir, "settings.json"), JSON.stringify({ attribution: { commit: "" } }));
  cpSync(join(template, "agents"), join(dir, "agents"), { recursive: true });
  return ["--mcp-config", "/run/t3/mcp.json", "--append-system-prompt-file", "/run/t3/system.md"];
}

/** Tool calls with their results, the same shape for both CLIs. */
function readTrace(stdout) {
  const calls = new Map();
  const flat = (x) => (typeof x === "string" ? x : Array.isArray(x) ? x.map((b) => b.text ?? "").join("\n") : JSON.stringify(x ?? ""));
  for (const line of stdout.split("\n")) {
    if (!line.startsWith("{")) continue;
    let event;
    try { event = JSON.parse(line); } catch { continue; }
    for (const block of Array.isArray(event.message?.content) ? event.message.content : []) {
      if (block.type === "tool_use") calls.set(block.id, { tool: block.name, input: block.input });
      if (block.type === "tool_result" && calls.has(block.tool_use_id)) {
        Object.assign(calls.get(block.tool_use_id), { output: flat(block.content).slice(0, 4000), error: block.is_error === true });
      }
    }
    const item = event.type === "item.completed" ? event.item : undefined;
    if (item?.type === "command_execution") calls.set(item.id, { tool: "Bash", input: { command: item.command }, output: (item.aggregated_output ?? "").slice(0, 4000), error: item.exit_code !== 0 });
    if (item?.type === "mcp_tool_call") calls.set(item.id, { tool: `mcp__${item.server}__${item.tool}`, input: item.arguments, output: flat(item.result).slice(0, 4000) });
  }
  return [...calls.values()];
}

function load(name) {
  const { rows, ...meta } = JSON.parse(readFileSync(join(varDir, name, "results.json"), "utf8"));
  const cases = {};
  for (const row of rows) (cases[row.id] ??= []).push(row);
  return { meta, cases };
}
function mean(list) {
  return list.length ? list.reduce((a, b) => a + b, 0) / list.length : NaN;
}
function show(score) {
  return Number.isNaN(score) ? "-" : score.toFixed(2);
}
function scores(rows) {
  return rows.filter((r) => !r.error).map((r) => r.score);
}

function summary(name) {
  const { meta, cases } = load(name);
  console.log(`\n${name}: ${meta.model} ${meta.effort}, ${meta.ref ?? "working tree"}`);
  for (const id of Object.keys(cases).sort()) {
    const s = scores(cases[id]);
    console.log(`${id.padEnd(22)} ${show(mean(s))}  ${s.map((x) => x.toFixed(2)).join(" ")}${s.length < cases[id].length ? `  (${cases[id].length - s.length} errors)` : ""}`);
  }
  console.log(`${"mean of cases".padEnd(22)} ${show(mean(Object.values(cases).map((r) => mean(scores(r))).filter((x) => !Number.isNaN(x))))}`);
}

function compare(a, b) {
  const [x, y] = [load(a), load(b)];
  const all = [...new Set([...Object.keys(x.cases), ...Object.keys(y.cases)])].sort();
  const pairs = all.map((id) => [id, mean(scores(x.cases[id] ?? [])), mean(scores(y.cases[id] ?? []))]);
  for (const [id, before, after] of pairs) console.log(`${id.padEnd(22)} ${show(before)} -> ${show(after)}${after < before - 0.05 ? "  WORSE" : ""}`);
  const scored = pairs.filter(([, before, after]) => !Number.isNaN(before) && !Number.isNaN(after));
  const left = pairs.length - scored.length;
  console.log(`${"mean of cases".padEnd(22)} ${show(mean(scored.map((p) => p[1])))} -> ${show(mean(scored.map((p) => p[2])))}${left ? `  (${left} cases left out: no score on one side)` : ""}`);
}
