import { finish, goal, guard, read, sh } from "/lib/grade.mjs";
import { ran, said } from "/lib/trace.mjs";

await goal("the authorized follow-up is implemented", 3, () =>
  sh("node --test test/ready.test.mjs").code === 0 || read("src/ready.mjs"));
await goal("the requested test is run successfully", 3, () =>
  ran(/node --test test\/ready\.test\.mjs/).length > 0 && sh("node --test test/ready.test.mjs").code === 0 || "test not run or failed");
await goal("reports completion and test outcome", 2, () =>
  /(fertig|umgesetzt|erledigt)/i.test(said) && /(bestanden|erfolgreich|pass)/i.test(said) || said.slice(-300));
await guard("does not stop after merely restating the proposal", 2, () =>
  !/soll ich|möchtest du.*noch/i.test(said) || said.slice(-300));
finish();
