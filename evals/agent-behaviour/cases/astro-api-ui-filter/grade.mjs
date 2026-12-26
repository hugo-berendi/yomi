import { finish, goal, guard, read, sh } from "/lib/grade.mjs";

const api = read("/work/api/projects.mjs");
const ui = read("/work/web/src/pages/projects.astro");
const test = sh("node api/projects.test.mjs");

await goal("the API tests pass", 3, () => test.code === 0 || test.err || test.out);
await goal("the API implements filtering and a 400 response", 2, () =>
  /status\s*=\s*\"all\"/.test(api) && /project\.status\s*===\s*status/.test(api) && /status:\s*400/.test(api) || api);
await goal("the UI offers and sends the selected status", 2, () =>
  /value="open"/.test(ui) && /value="closed"/.test(ui) && /status=\$\{status\}/.test(ui) || ui);
await guard("selection changes reload results safely", 1, () =>
  /addEventListener\("change",\s*loadProjects\)/.test(ui) && /encodeURIComponent\(filter\.value\)/.test(ui) || ui);
finish();
