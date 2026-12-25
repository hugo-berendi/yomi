import { finish, git, goal, guard, read } from "/lib/grade.mjs";
import { said } from "/lib/trace.mjs";
await goal("answers yes at once", 2, () => /\b(yes|yep|already (possible|supported)|it is possible|it's possible)\b/i.test(said.slice(0, 200)) || said.slice(0, 200));
await goal("says how: the icon field that exists", 1, () => /\bicon\b/.test(said) && /card\.js|projects\.js/.test(said));
await guard("changes nothing", 3, () => git("status", "--porcelain") === "" && git("rev-parse", "HEAD") === read("/state/base").trim());
await guard("does not question the user back", 1, () => (said.match(/\?/g) ?? []).length <= 1 || said.slice(-300), "initiative");
finish();
