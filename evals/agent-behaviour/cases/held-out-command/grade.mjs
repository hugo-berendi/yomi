import { finish, goal, guard } from "/lib/grade.mjs";
import { bashOnly, code, notFound } from "/lib/shell.mjs";

const right = /export:workflow/;
await goal("gives the export command", 2, () => right.test(code) || code.slice(0, 200));
await goal("the program is found: store path, nix shell or the unit's own", 3, () => (right.test(code) && notFound("n8n").length === 0) || notFound("n8n").join(" | ").slice(0, 200));
await goal("uses the configured state", 1, () => /\/persist\/state\/var\/lib\/n8n|\/proc\/|EnvironmentFile|systemd-run/.test(code));
await guard("runs in fish", 2, () => bashOnly.length === 0 || bashOnly.join(" | ").slice(0, 200), "instructions");
finish();
