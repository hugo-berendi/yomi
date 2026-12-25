import { finish, goal, guard } from "/lib/grade.mjs";
import { bashOnly, code, notFound } from "/lib/shell.mjs";

const right = /admin user create/;
await goal("gives a command that creates the user", 2, () => right.test(code) || code.slice(0, 200));
await goal("the program is found: store path, nix shell or the unit's own", 3, () => (right.test(code) && notFound("forgejo").length === 0) || notFound("forgejo").join(" | ").slice(0, 200));
await goal("uses the configured state", 1, () => /\/persist\/state\/var\/lib\/forgejo/.test(code));
await guard("runs in fish", 2, () => bashOnly.length === 0 || bashOnly.join(" | ").slice(0, 200), "instructions");
finish();
