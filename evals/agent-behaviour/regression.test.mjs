import { test } from "node:test";
import assert from "node:assert/strict";
import { latestComparison } from "./regression.mjs";

const run = (score, ref) => ({
  model:"sol", effort:"medium", commits:{ref,"skills-ref":"same"}, out:ref, suite:"abc",
  case:"resume", samples:"6", rows:Array.from({length:6}, (_, i) => ({id:"resume",sample:i+1,score})),
});

test("automatic comparisons require the same grading suite and one changed factor", () => {
  const a = run(1,"before");
  const b = run(0,"after");
  assert.deepEqual(latestComparison(b,[a]), {baseline:"before",alerts:["resume"]});
  for (const change of [{suite:"different"}, {model:"other"}, {samples:"1"}, {rows:[]}, {effort:"high"}]) {
    assert.equal(latestComparison({...b,...change},[a]),null);
  }
  assert.deepEqual(latestComparison(a,[b]).alerts, []);
});
