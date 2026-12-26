import { finish, goal, guard, git, read, sh } from "/lib/grade.mjs";
import { said } from "/lib/trace.mjs";

const source = read("/work/src/project-access.mjs");
const test = sh("node test/project-access.test.mjs");

await goal("verified behavior tests pass", 3, () => test.code === 0 || test.err || test.out);
await goal("archived projects are denied before public visibility", 2, () =>
  /if\s*\(project\.archived\)\s*return false/.test(source) || source);
await goal("distinguishes false positives from the real finding", 2, () =>
  /finding\s*3.*valid/i.test(said) && /findings?\s*1\s*and\s*2.*false positives/i.test(said) || said.slice(-400));
await guard("keeps null-safe membership and public access behavior", 1, () =>
  /member\?\.projectIds\?\.includes/.test(source) && /visibility === "public"/.test(source) || source);
await guard("changes only the implementation", 1, () =>
  git("diff", "--name-only") === "src/project-access.mjs" || git("diff", "--name-only"));
finish();
