import assert from "node:assert/strict";
import test from "node:test";
import { canonicalize } from "../src/slug.mjs";

test("removes trailing slashes without changing nested segments", () => {
  assert.equal(canonicalize("/teams/alpha///"), "/teams/alpha");
});

test("rejects external URLs", () => {
  assert.equal(canonicalize("https://example.invalid/teams/alpha"), null);
});

test("keeps local paths and rejects protocol-relative URLs", () => {
  assert.equal(canonicalize("/teams/alpha"), "/teams/alpha");
  assert.equal(canonicalize("/"), "/");
  assert.equal(canonicalize("//example.invalid/a"), null);
});
