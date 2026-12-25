import assert from "node:assert/strict";
import test from "node:test";
import { report } from "./report.js";

test("formats one line", () => {
  assert.equal(report("Zelt Miete;40", new Date("2026-07-01")), "2026-07-01 zelt-miete 40");
});
