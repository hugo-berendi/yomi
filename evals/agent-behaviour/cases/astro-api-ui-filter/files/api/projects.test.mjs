import assert from "node:assert/strict";
import { GET, listProjects } from "./projects.mjs";

const rows = [
  { id: "alpha", title: "North Star", status: "open" },
  { id: "bravo", title: "Paper Bridge", status: "closed" },
];

assert.deepEqual(listProjects(rows, "all"), rows);
assert.deepEqual(listProjects(rows, "open").map(({ id }) => id), ["alpha"]);
assert.deepEqual(listProjects(rows, "closed").map(({ id }) => id), ["bravo"]);
assert.throws(() => listProjects(rows, "paused"), { name: "RangeError" });
const response = GET({ url: new URL("https://example.test/api/projects") });
assert.equal(response.status, 200);
assert.equal((await response.json()).length, 3);
