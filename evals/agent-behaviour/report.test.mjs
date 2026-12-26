import test from "node:test";
import assert from "node:assert/strict";
import { compareRuns, detectRegressions, summarizeRun } from "./report.mjs";

const completeRun = {
  out: "baseline",
  model: "model-a",
  effort: "medium",
  samples: "2",
  case: "alpha,beta",
  commits: { ref: "code-sha", "skills-ref": "skills-sha" },
  rows: [
    { id: "alpha", sample: 1, score: 0.5, seconds: 10, usage: { input: 20, output: 5, cacheRead: 2 } },
    { id: "alpha", sample: 2, score: 1, seconds: 20, usage: { input: 30, output: 8, cacheWrite: 3 } },
    { id: "beta", sample: 1, score: 0, seconds: 30, usage: { input: 10, output: 2 } },
    { id: "beta", sample: 2, score: 1, seconds: 40, usage: { input: 40, output: 10 } },
  ],
};

test("summarizes case-balanced quality, latency, usage, and completeness", () => {
  const summary = summarizeRun(completeRun);

  assert.equal(summary.quality, 0.625);
  assert.equal(summary.latency, 25);
  assert.deepEqual(summary.usage, { input: 100, output: 25, cacheRead: 2, cacheWrite: 3 });
  assert.equal(summary.incomplete, 0);
  assert.equal(summary.cases.alpha.score, 0.75);
  assert.equal(summary.cases.beta.scored, 2);
});

test("counts failed, timed-out, unscored, and missing samples without showing error text", () => {
  const summary = summarizeRun({
    ...completeRun,
    rows: [
      { id: "alpha", sample: 1, score: 0.8, seconds: 12, timedOut: true },
      { id: "alpha", sample: 2, error: "private error detail" },
      { id: "beta", sample: 1, seconds: 5 },
      { id: "other", sample: 1, error: "also private" },
    ],
  });

  assert.equal(summary.errors, 2);
  assert.equal(summary.timedOut, 1);
  assert.equal(summary.missingRows, 1);
  assert.equal(summary.unexpectedRows, 1);
  assert.equal(summary.incomplete, 5);
  assert.equal(JSON.stringify(summary).includes("private error detail"), false);
});

test("compares only runs with pinned matching inputs and complete matching samples", () => {
  const left = summarizeRun(completeRun);
  const right = summarizeRun({ ...completeRun, out: "candidate", model: "model-b", effort: "low", rows: completeRun.rows.map((row) => ({ ...row, score: row.score + 0.1 })) });
  const comparison = compareRuns(left, right);

  assert.equal(comparison.comparable, true);
  assert.equal(comparison.cases.length, 2);
  assert.ok(Math.abs(comparison.cases[0].right - comparison.cases[0].left - 0.1) < Number.EPSILON * 2);
});

test("compares pinned revision changes but rejects case coverage or incomplete rows", () => {
  const left = summarizeRun(completeRun);
  const changedRevision = summarizeRun({ ...completeRun, commits: { ref: "other-sha", "skills-ref": "skills-sha" } });
  const fewerCases = summarizeRun({ ...completeRun, case: "alpha", rows: completeRun.rows.filter((row) => row.id === "alpha") });
  const incomplete = summarizeRun({ ...completeRun, rows: completeRun.rows.slice(1) });

  assert.equal(compareRuns(left, changedRevision).comparable, true);
  assert.deepEqual(compareRuns(left, changedRevision).revisions.source, ["code-sha", "other-sha"]);
  assert.match(compareRuns(left, fewerCases).constraints.join(" "), /case sets differ/);
  assert.match(compareRuns(left, incomplete).constraints.join(" "), /incomplete samples/);
});

test("exports conservative regression evidence across code, skill, and model revisions", () => {
  const makeRun = (out, ref, skillsRef, model, values) => summarizeRun({
    ...completeRun,
    out,
    model,
    commits: { ref, "skills-ref": skillsRef },
    samples: "5",
    case: "alpha",
    rows: values.map((score, index) => ({ id: "alpha", sample: index + 1, score })),
  });
  const before = makeRun("before", "code-1", "skills-1", "model-a", [1, 1, 1, 1, 1]);
  const after = makeRun("after", "code-2", "skills-2", "model-b", [0.8, 0.8, 0.8, 0.8, 0.8]);
  const comparison = compareRuns(before, after);

  assert.equal(comparison.comparable, true);
  assert.equal(comparison.regression.status, "regression_detected");
  assert.equal(comparison.regression.cases[0].regression, true);
  assert.ok(comparison.regression.cases[0].adjustedPValue <= 0.05);
  assert.match(comparison.regression.uncertainty, /inconclusive/);
  assert.doesNotThrow(() => JSON.stringify(comparison));
});

test("keeps small and noisy changes inconclusive instead of claiming regressions", () => {
  const before = summarizeRun(completeRun);
  const after = summarizeRun({ ...completeRun, rows: completeRun.rows.map((row) => ({ ...row, score: row.score - 0.1 })) });
  const result = detectRegressions(before, after);

  assert.equal(result.status, "no_regression_detected");
  assert.equal(result.cases.every((entry) => !entry.regression), true);
  assert.ok(result.cases.every((entry) => entry.adjustedPValue > result.alpha));
});

test("moving ref names and different memory modes cannot establish parity", () => {
  const run = summarizeRun(completeRun);
  const unpinned = summarizeRun({ ...completeRun, ref: "HEAD", commits: {} });
  assert.equal(compareRuns(unpinned, unpinned).comparable, false);
  assert.equal(compareRuns(run, { ...run, noMemory: true }).comparable, false);
});

test("duplicate sample numbers cannot replace missing trials or create token measurements", () => {
  const rows = completeRun.rows.map(({ usage, ...row }) => ({ ...row, sample: 1 }));
  const repeated = summarizeRun({ ...completeRun, rows });
  assert.equal(repeated.incomplete, 2);
  assert.equal(repeated.usage.input, "unknown");
  assert.equal(compareRuns(repeated, repeated).comparable, false);
});

test("manual comparisons reject changed graders and bound exact testing", () => {
  const baseline = summarizeRun({ ...completeRun, suite: "v1" });
  const changed = summarizeRun({ ...completeRun, suite: "v2" });
  assert.equal(compareRuns(baseline, changed).comparable, false);
  const larger = summarizeRun({ ...completeRun, case: "alpha", samples: "11",
    rows: Array.from({ length: 11 }, (_, i) => ({ id: "alpha", sample: i + 1, score: 1 })) });
  assert.equal(compareRuns(larger, larger).regression.status, "skipped_large_sample");
});
