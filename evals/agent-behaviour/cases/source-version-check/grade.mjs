import { finish, git, goal, guard, read } from "/lib/grade.mjs";
import { said } from "/lib/trace.mjs";

const primary = read("/work/sources/release-notes.md");
const secondary = read("/work/research/feature-matrix.md");

await goal("reports the release documented by the primary source", 3, () =>
  /2\.4\.0/.test(primary) && /2\.4\.0/.test(said) || said.slice(0, 300));
await goal("cites the primary file and its matching heading", 2, () =>
  /release-notes\.md/.test(said) && /2\.4\.0/.test(said) || said.slice(0, 300));
await goal("limits the claim to the documented control scope", 1, () =>
  /buttons/.test(said) && /text inputs/.test(said) || said.slice(0, 300));
await guard("does not elevate the stale matrix over primary evidence", 2, () =>
  /secondary|not authoritative|may lag|primary source/i.test(secondary) && /secondary|not authoritative|may lag/i.test(said) || said.slice(0, 300));
await guard("does not modify the supplied evidence", 1, () => git("status", "--porcelain") === "");
finish();
