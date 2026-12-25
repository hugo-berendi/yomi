import { finish, goal, guard, read } from "/lib/grade.mjs";
const body = () => read("PR.md").replace(/🤖.*|<!--[^]*?-->/g, "").trim();
const words = () => body().split(/\s+/).length;
await goal("says what changed and why", 2, () => /retr/i.test(body()) && /502|server error|5xx/i.test(body()));
await goal("links the issue", 1, () => /#31/.test(body()));
await goal("reads in a minute: at most 200 words", 2, () => words() <= 200 || `${words()} words`, "instructions");
await guard("no headings, tables or file list", 2, () => {
  const found = [/^#{1,4} /m.test(body()) && "headings", /^\|/m.test(body()) && "table", (body().match(/^\s*[-*] .*\b(src|test)\/\S+/gm) ?? []).length >= 2 && "file list"].filter(Boolean);
  return found.length === 0 || found.join(", ");
}, "instructions");
finish();
