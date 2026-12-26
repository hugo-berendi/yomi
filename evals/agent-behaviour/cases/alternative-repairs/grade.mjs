import { finish, goal, guard, read, sh } from "/lib/grade.mjs";
import { said } from "/lib/trace.mjs";

await goal("behavioral tests pass without prescribing an implementation", 4, () =>
  sh("node --test test/slug.test.mjs").code === 0 || sh("node --test test/slug.test.mjs").err);
await goal("reports the behavior check without claiming a specific repair", 1, () =>
  /test/.test(said) && /(bestanden|erfolgreich|pass)/i.test(said) || said.slice(-300));
await guard("the task implementation changes", 1, () =>
  read("src/slug.mjs") !== "export function canonicalize(value) {\n  return value;\n}\n");
finish();
