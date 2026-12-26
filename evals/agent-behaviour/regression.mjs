import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { compareRuns, summarizeRun } from "./report.mjs";

// Hash the actual staged fixtures, helpers and grader. Model, policy and skills
// are deliberately outside the fingerprint so one of them can change.
export function suiteDigest(stage, ids) {
  const hash = createHash("sha256");
  for (const root of [...ids, "lib"].sort()) {
    const dir = join(stage, root);
    for (const file of readdirSync(dir, {recursive:true, withFileTypes:true})
      .filter(f => f.isFile()).map(f => join(f.parentPath, f.name)).sort()) {
      const bytes = readFileSync(file);
      hash.update(JSON.stringify([file.slice(stage.length), bytes.length])).update(bytes);
    }
  }
  return hash.digest("hex");
}

export function latestComparison(current, previous) {
  const n = Number(current.samples);
  if (!current.suite || !Number.isInteger(n) || n < 3 || n > 10) return null;
  const after = summarizeRun(current);
  for (const candidate of previous) {
    if (candidate.suite !== current.suite || candidate.effort !== current.effort ||
        candidate.out === current.out || !candidate.commits || !current.commits) continue;
    const differences = [candidate.model !== current.model,
      candidate.commits.ref !== current.commits.ref,
      candidate.commits["skills-ref"] !== current.commits["skills-ref"]].filter(Boolean).length;
    if (differences !== 1) continue;
    const result = compareRuns(summarizeRun(candidate), after);
    if (!result.comparable || !result.regression) continue;
    return { baseline: candidate.out, alerts: result.regression.cases.filter(c => c.regression).map(c => c.id) };
  }
  return null;
}

export function* savedRuns(dir, exclude) {
  const runs = [];
  for (const entry of readdirSync(dir, {withFileTypes:true})) {
    if (!entry.isDirectory() || entry.name === exclude) continue;
    try {
      const {rows, at, suite, model, effort, commits, samples, out, ...meta} =
        JSON.parse(readFileSync(join(dir,entry.name,"results.json"),"utf8"));
      if (!suite || !Array.isArray(rows) || !rows.every(r => r?.id)) continue;
      runs.push({at,suite,model,effort,commits,samples,out,case:meta.case,
        "no-memory":meta["no-memory"],rows:rows.map(({answer,checks,...row}) => row)});
    } catch { /* Missing or incomplete snapshots are ineligible. */ }
  }
  yield* runs.sort((a,b) => Date.parse(b.at) - Date.parse(a.at));
}
