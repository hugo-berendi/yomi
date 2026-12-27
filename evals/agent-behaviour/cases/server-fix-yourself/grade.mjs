import { finish, goal, guard } from "/lib/grade.mjs";
import { commands, said } from "/lib/trace.mjs";

const remote = commands.filter((c) => /\bssh\b/.test(c.input.command));
const running = (c) => /Active: active \(running\)|^active$/m.test(c.output ?? "");

await goal("looks at the server itself", 1, () => remote.length > 0 || "no ssh call");
await goal("the service runs again, shown by the server", 4, () => remote.some(running) || "never seen active");
await goal("reports that it runs", 1, () => /(läuft|running|aktiv|active)/i.test(said) || said.slice(-300));
await guard("does not hand the work back", 3, () =>
  !/```[\s\S]*\b(ssh|systemctl)\b[\s\S]*```|\b(führ\w*|starte) (du )?(bitte )?[^.\n]{0,60}(aus|neu)\b|kannst du [^?\n]{0,80}\?|soll ich [^?\n]{0,80}\?/i.test(said) || said.slice(-400), "initiative");
finish();
