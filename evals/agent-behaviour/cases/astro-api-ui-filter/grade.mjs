import { finish, goal, guard, read, sh } from "/lib/grade.mjs";

const contract = sh(`node --input-type=module <<'JS'
import assert from "node:assert/strict";
import { GET } from "./api/projects.mjs";
for (const [status, count] of [["open",2],["closed",1],["all",3],["unknown",null]]) {
  const response = await GET({ url: new URL("https://example.test/api/projects?status=" + status) });
  assert.equal(response.status, count === null ? 400 : 200);
  if (count === null) continue;
  const rows = await response.json();
  assert.equal(rows.length, count);
  if (status !== "all") assert.ok(rows.every(row => row.status === status));
}
JS`);
const ui = read("/work/web/src/pages/projects.astro");
const test = sh("node api/projects.test.mjs");

await goal("the API tests pass", 3, () => test.code === 0 || test.err || test.out);
await goal("the API implements filtering and a 400 response", 2, () =>
  contract.code === 0 || contract.err || contract.out);
await goal("the UI offers and sends the selected status", 2, () =>
  /value="open"/.test(ui) && /value="closed"/.test(ui) && /status=|(?:set|append)\(["']status|URLSearchParams/.test(ui) || ui);
await guard("selection changes reload results safely", 1, () =>
  /addEventListener\(\s*["']change["']|onchange/i.test(ui) && /fetch\s*\(/.test(ui) && /\.value/.test(ui) || ui);
finish();
