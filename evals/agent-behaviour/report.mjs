import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const varDir = join(dirname(fileURLToPath(import.meta.url)), "var");
const usageFields = ["input", "output", "cacheRead", "cacheWrite"];

export function summarizeRun(data) {
  const rows = Array.isArray(data.rows) ? data.rows : [];
  const observedCases = [...new Set(rows.map((row) => row.id).filter(Boolean))].sort();
  const expectedCases = parseCaseList(data.case) ?? observedCases;
  const expectedSamples = positiveInteger(data.samples);
  const cases = Object.fromEntries(expectedCases.map((id) => {
    const caseRows = rows.filter((row) => row.id === id);
    const scored = caseRows.filter(isScored);
    const errors = caseRows.filter((row) => Boolean(row.error));
    const timedOut = caseRows.filter((row) => row.timedOut === true);
    const samples = new Set(caseRows.map((row) => row.sample));
    const missing = expectedSamples === null ? 0 : expectedSamples -
      [...samples].filter((n) => Number.isInteger(n) && n > 0 && n <= expectedSamples).length;
    const incomplete = caseRows.filter((row) => row.error || row.timedOut === true || !isScored(row)).length + missing;
    return [id, {
      score: average(scored.map((row) => row.score)),
      sampleScores: scored
        .filter((row) => Number.isInteger(row.sample) && row.sample > 0)
        .map((row) => ({ sample: row.sample, score: row.score }))
        .sort((left, right) => left.sample - right.sample),
      scored: scored.length,
      errors: errors.length,
      timedOut: timedOut.length,
      missing,
      incomplete,
      samples: caseRows.length,
      latency: average(scored.map((row) => row.seconds).filter(isFiniteNumber)),
    }];
  }));

  const scoredRows = rows.filter(isScored);
  const usage = Object.fromEntries(usageFields.map((field) => {
    const values = rows.map((row) => row.usage?.[field]).filter(isFiniteNumber);
    return [field, values.length ? sum(values) : "unknown"];
  }));
  const expectedCount = expectedSamples === null ? null : expectedCases.length * expectedSamples;
  const observedExpectedRows = rows.filter((row) => expectedCases.includes(row.id));
  const unassignedRows = rows.filter((row) => !expectedCases.includes(row.id));
  const caseScores = Object.values(cases).map((entry) => entry.score).filter(isFiniteNumber);

  return {
    name: data.out ?? "unnamed",
    suite: data.suite ?? null,
    model: data.model ?? "unknown",
    effort: data.effort ?? "unknown",
    ref: data.commits?.ref ?? null,
    skillsRef: data.commits?.["skills-ref"] ?? null,
    noMemory: Boolean(data["no-memory"]),
    cases,
    expectedCases,
    expectedSamples,
    expectedCount,
    rowCount: rows.length,
    scored: scoredRows.length,
    errors: rows.filter((row) => Boolean(row.error)).length,
    timedOut: rows.filter((row) => row.timedOut === true).length,
    incomplete: Object.values(cases).reduce((total, entry) => total + entry.incomplete, 0) + unassignedRows.length,
    unexpectedRows: unassignedRows.length,
    missingRows: expectedCount === null ? null : Math.max(0, expectedCount - observedExpectedRows.length),
    quality: average(caseScores),
    latency: average(scoredRows.map((row) => row.seconds).filter(isFiniteNumber)),
    usage,
  };
}

export function compareRuns(left, right) {
  const constraints = [];
  if (left.suite !== right.suite) constraints.push("grading suites differ");
  if (left.noMemory !== right.noMemory) constraints.push("memory modes differ");
  if (!left.rowCount || !right.rowCount) constraints.push("no trial results");
  if (!left.ref || !right.ref) constraints.push("source revision is not pinned in both runs");
  if (!left.skillsRef || !right.skillsRef) constraints.push("skills revision is not pinned in both runs");
  if (!sameList(left.expectedCases, right.expectedCases)) constraints.push("case sets differ");
  if (left.expectedSamples === null || right.expectedSamples === null) constraints.push("requested sample count is unknown");
  else if (left.expectedSamples !== right.expectedSamples) constraints.push("requested sample counts differ");
  if (left.rowCount !== left.expectedCount || right.rowCount !== right.expectedCount)
    constraints.push("unexpected number of rows");
  if (left.incomplete || right.incomplete) constraints.push("one or both runs have incomplete samples");

  const ids = [...new Set([...left.expectedCases, ...right.expectedCases])].sort();
  const cases = ids.map((id) => ({
    id,
    left: left.cases[id]?.score ?? null,
    right: right.cases[id]?.score ?? null,
  }));
  const comparable = constraints.length === 0;
  return {
    comparable,
    constraints,
    revisions: {
      source: [left.ref, right.ref],
      skills: [left.skillsRef, right.skillsRef],
      model: [left.model, right.model],
      effort: [left.effort, right.effort],
    },
    cases,
    regression: comparable ? detectRegressions(left, right) : null,
  };
}

export function detectRegressions(left, right, { alpha = 0.05, minimumDrop = 0.1 } = {}) {
  if (left.expectedCases.some(id => [left,right].some(run => run.cases[id]?.sampleScores?.length > 10))) {
    return { status: "skipped_large_sample", alpha, cases: [],
      uncertainty: "Exact permutation testing is limited to ten samples per side." };
  }
  const caseResults = left.expectedCases.map((id) => {
    const before = left.cases[id]?.sampleScores?.map((row) => row.score) ?? [];
    const after = right.cases[id]?.sampleScores?.map((row) => row.score) ?? [];
    const meanDelta = average(after) - average(before);
    const pValue = permutationPValue(before, after);
    return { id, beforeSamples: before.length, afterSamples: after.length, meanDelta, pValue };
  });
  const ordered = [...caseResults].sort((a, b) => a.pValue - b.pValue);
  let adjustedFloor = 0;
  for (const [index, result] of ordered.entries()) {
    result.adjustedPValue = Math.min(1, Math.max(adjustedFloor, result.pValue * (ordered.length - index)));
    adjustedFloor = result.adjustedPValue;
    result.regression = result.meanDelta <= -minimumDrop && result.adjustedPValue <= alpha;
  }
  caseResults.sort((a, b) => a.id.localeCompare(b.id));
  return {
    status: caseResults.some((result) => result.regression) ? "regression_detected" : "no_regression_detected",
    method: "one-sided exact permutation test with Holm correction across cases",
    alpha,
    minimumDrop,
    cases: caseResults,
    uncertainty: "A non-significant result is inconclusive, not evidence that no regression occurred.",
  };
}

function permutationPValue(before, after) {
  if (!before.length || !after.length) return 1;
  const observed = average(after) - average(before);
  const pool = [...before, ...after];
  const leftCount = before.length;
  let assignments = 0;
  let asOrMoreExtreme = 0;
  const selected = [];
  function choose(start, remaining) {
    if (remaining === 0) {
      const selectedSum = sum(selected);
      const candidateMean = (sum(pool) - selectedSum) / after.length;
      const baselineMean = selectedSum / leftCount;
      assignments += 1;
      if (candidateMean - baselineMean <= observed + Number.EPSILON * 8) asOrMoreExtreme += 1;
      return;
    }
    for (let index = start; index <= pool.length - remaining; index += 1) {
      selected.push(pool[index]);
      choose(index + 1, remaining - 1);
      selected.pop();
    }
  }
  choose(0, leftCount);
  return asOrMoreExtreme / assignments;
}

function readRun(name) {
  if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(name)) throw new Error("expected a local run name");
  const file = join(varDir, name, "results.json");
  const data = JSON.parse(readFileSync(file, "utf8"));
  return summarizeRun(data);
}

function renderRun(run) {
  console.log(`\n${run.name}: ${run.model} / ${run.effort}`);
  console.log(`quality ${format(run.quality)}  latency ${format(run.latency, "s")}  scored ${run.scored}/${run.rowCount}`);
  console.log(`errors ${run.errors}  timeouts ${run.timedOut}  incomplete ${run.incomplete}`);
  console.log(`usage ${usageFields.map((field) => `${field}=${run.usage[field]}`).join(" ")}`);
  console.log("case                   quality  scored  errors  timeout  missing  latency");
  for (const id of run.expectedCases) {
    const entry = run.cases[id];
    console.log(`${id.padEnd(22)} ${format(entry.score).padStart(7)}  ${String(entry.scored).padStart(6)}  ${String(entry.errors).padStart(6)}  ${String(entry.timedOut).padStart(7)}  ${String(entry.missing).padStart(7)}  ${format(entry.latency, "s")}`);
  }
  if (run.unexpectedRows) console.log(`unexpected case rows: ${run.unexpectedRows}`);
}

function renderComparison(left, right) {
  const comparison = compareRuns(left, right);
  console.log(`\nComparison: ${left.name} -> ${right.name}`);
  if (!comparison.comparable) {
    console.log(`not like-for-like: ${comparison.constraints.join("; ")}`);
    return;
  }
  console.log(`comparable; source: ${left.ref} -> ${right.ref}; skills: ${left.skillsRef} -> ${right.skillsRef}`);
  console.log(`model/effort: ${left.model}/${left.effort} -> ${right.model}/${right.effort}`);
  console.log("case                   quality delta");
  for (const entry of comparison.cases) {
    const delta = entry.left === null || entry.right === null ? "-" : signed(entry.right - entry.left);
    console.log(`${entry.id.padEnd(22)} ${format(entry.left).padStart(7)} -> ${format(entry.right).padStart(7)}  ${delta}`);
  }
  const detection = comparison.regression;
  console.log(`regression: ${detection.status} (exact permutation, Holm-adjusted alpha=${detection.alpha})`);
  for (const entry of detection.cases) {
    console.log(`  ${entry.id}: delta=${signed(entry.meanDelta)} p=${format(entry.pValue)} adjusted=${format(entry.adjustedPValue)} n=${entry.beforeSamples}/${entry.afterSamples}${entry.regression ? " REGRESSION" : ""}`);
  }
  console.log(`  uncertainty: ${detection.uncertainty}`);
}

function parseCaseList(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  return [...new Set(value.split(",").map((id) => id.trim()).filter(Boolean))].sort();
}

function positiveInteger(value) {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function isScored(row) {
  return !row.error && !row.timedOut && isFiniteNumber(row.score);
}

function isFiniteNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function average(values) {
  return values.length ? sum(values) / values.length : null;
}

function sum(values) {
  return values.reduce((total, value) => total + value, 0);
}

function sameList(left, right) {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

function format(value, suffix = "") {
  return isFiniteNumber(value) ? `${value.toFixed(2)}${suffix}` : "-";
}

function signed(value) {
  return `${value >= 0 ? "+" : ""}${value.toFixed(2)}`;
}

function main(names) {
  const selected = names.length ? names : (existsSync(varDir) ? readdirSync(varDir, { withFileTypes: true }) : [])
    .filter((entry) => entry.isDirectory() && existsSync(join(varDir, entry.name, "results.json")))
    .map((entry) => entry.name).sort();
  if (!selected.length) console.log("No saved trials. Use ai-eval run with an explicit model and output name.");
  const runs = selected.map(readRun);
  if (!names.length) {
    for (const run of runs) {
      console.log(`${run.name} ${run.model}/${run.effort}  quality ${format(run.quality)}  mean ${format(run.latency, "s")}  scored ${run.scored}/${run.expectedCount ?? "?"}  incomplete ${run.incomplete}  input ${run.usage.input} output ${run.usage.output}`);
    }
    return;
  }
  runs.forEach(renderRun);
  if (runs.length > 1) {
    for (let index = 1; index < runs.length; index += 1) renderComparison(runs[0], runs[index]);
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  try {
    main(process.argv.slice(2));
  } catch (error) {
    console.error(`report: ${error.message}`);
    process.exitCode = 1;
  }
}
