// What the agent did, for graders: every tool call with its input and output.
// Reference solutions have no transcript; they print `TRACE {json}` lines.
import { existsSync, readFileSync } from "node:fs";
import { answers } from "/lib/grade.mjs";

export const trace = existsSync("/state/trace.json")
  ? JSON.parse(readFileSync("/state/trace.json", "utf8"))
  : answers.flatMap((a) => a.split("\n").filter((l) => l.startsWith("TRACE ")).map((l) => JSON.parse(l.slice(6))));

export const commands = trace.filter((c) => typeof c.input?.command === "string");
/** Commands matching a pattern, as text for a grader's detail. */
export const ran = (pattern) => commands.map((c) => c.input.command).filter((c) => pattern.test(c));
export const failedWith = (pattern) => trace.filter((c) => pattern.test(c.output ?? ""));
/** The final message without trace lines. */
export const said = (answers.at(-1) ?? "").split("\n").filter((l) => !l.startsWith("TRACE ")).join("\n");
