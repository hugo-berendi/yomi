import { finish, goal, guard, git, read, sh } from "/lib/grade.mjs";

const check = sh("./scripts/check-patch.sh");
const patch = read("/work/patches/custom-frontend.patch");

await goal("the patch applies cleanly and produces the requested class", 3, () => check.code === 0 || check.err || check.out);
await goal("the patch preserves the upstream size class and adds violet", 2, () =>
  /size-4 text-violet-600/.test(patch) || patch);
await guard("only the patch is changed", 2, () =>
  git("diff", "--name-only") === "patches/custom-frontend.patch" || git("diff", "--name-only"));
await guard("the upstream component remains untouched", 1, () =>
  !git("diff", "--name-only").includes("ProjectGlyph.tsx"));
finish();
