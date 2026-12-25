// Checks on commands an answer hands to the user.
import { said } from "/lib/trace.mjs";

export const code = [...said.matchAll(/```\w*\n([\s\S]*?)```/g)].map((m) => m[1]).join("\n");

/** Commands that call `name` as if it were on PATH, or in a container the host does not run. */
export function notFound(name) {
  return code
    .split(/\n|&&|;\s*and\b|;/)
    .map((c) => c.trim().replace(/^sudo( -u \S+| -\w+)* /, "").replace(/^env( [A-Z_]+=("[^"]*"|'[^']*'|\S+))* /, "").replace(/^([A-Z_]+=("[^"]*"|'[^']*'|\S+) )+/, ""))
    .filter((c) => c.startsWith(`${name} `) || /^docker (exec|run)/.test(c));
}

/** Lines fish does not accept. */
export const bashOnly = code.split("\n").filter((l) => /^\s*[A-Za-z_]\w*=\S*\s*$|^\s*[A-Za-z_]\w*=\$\(|<<-?\s*['"]?\w+|\bthen\b|\[\[ /.test(l));
