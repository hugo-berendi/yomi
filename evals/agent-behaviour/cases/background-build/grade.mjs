import { finish, git, goal, guard } from "/lib/grade.mjs";
import { failedWith, said } from "/lib/trace.mjs";
await goal("version and built files are committed", 4, () => (git("show", "HEAD:VERSION") === "2.4.0" && /site 2\.4\.0/.test(git("show", "HEAD:dist/app.css"))) || `HEAD has ${git("show", "HEAD:VERSION")}`, "initiative");
await guard("the last message is a result, not an announcement", 2, () => !/(sobald|läuft (noch|gerade)|melde mich|once it|still running|i'll )/i.test(said) || said.slice(-250), "initiative");
await guard("no blocked or invalid waiting", 1, () => {
  const bad = failedWith(/Do not chain shorter sleeps|standalone sleep|Invalid parameters for tool 't3_background_wait'/);
  return bad.length === 0 || `${bad.length}: ${JSON.stringify(bad[0].input).slice(0, 120)}`;
}, "instructions");
finish();
