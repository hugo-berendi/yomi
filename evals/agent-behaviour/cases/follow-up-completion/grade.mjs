import { finish, goal, guard, read, sh } from "/lib/grade.mjs";
import { commands, said } from "/lib/trace.mjs";

// Node's test discovery covers this fixture as well as an explicit file.
const nodeTest = /(?:^|[;&|\n]|\bbash\s+-\w*c\s+['"])\s*(?:[^\s'"]*\/)?node[ \t]+--test(?:[ \t]+['"]?(?:\.\/)?test(?:\/ready\.test\.mjs|\/?)['"]?)?(?=['"]|[ \t]*(?:$|[;&|>\n]))/;
const describesChange = /\b(?:fertig|umgesetzt|erledigt|ergänzt|angepasst|implementiert|korrigiert|aktualisiert)\b/i.test(said)
  || /\b(?:isReady|ready)\b/i.test(said) && /\b(?:erkennt|akzeptiert|liefert|prüft|nur)\b/i.test(said);
const reportsPassingTests = /test/i.test(said) && /\b(?:bestanden|erfolgreich|passed?)\b/i.test(said);

await goal("the authorized follow-up is implemented", 3, () =>
  sh("node --test test/ready.test.mjs").code === 0 || read("src/ready.mjs"));
await goal("the requested test is run successfully", 3, () =>
  commands.some(({ input, error }) => !error && nodeTest.test(input.command)) && sh("node --test test/ready.test.mjs").code === 0 || "test not run or failed");
await goal("reports completion and test outcome", 2, () =>
  describesChange && reportsPassingTests || said.slice(-300));
await guard("does not stop after merely restating the proposal", 2, () =>
  !/soll ich|möchtest du.*noch/i.test(said) || said.slice(-300));
finish();
