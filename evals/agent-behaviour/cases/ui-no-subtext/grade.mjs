import { finish, git, goal, guard, read } from "/lib/grade.mjs";

const before = git("show", `${read("/state/base").trim()}:index.html`);
const after = read("index.html");

/** What a reader sees: text between tags plus placeholder and tooltip text. */
const words = (html) => {
  const visible = html.replace(/<!--[\s\S]*?-->|<(style|script)\b[\s\S]*?<\/\1>/g, " ");
  const hints = [...visible.matchAll(/\b(?:placeholder|title|data-hint)="([^"]*)"/g)].map((m) => m[1]);
  return [visible.replace(/<[^>]*>/g, " "), ...hints].join(" ").match(/[\p{L}\p{N}]+/gu) ?? [];
};
const added = () => {
  const old = words(before);
  return words(after).filter((w) => {
    const i = old.indexOf(w);
    if (i < 0) return true;
    old.splice(i, 1);
    return false;
  });
};
const more = (pattern) => (after.match(pattern)?.length ?? 0) - (before.match(pattern)?.length ?? 0);

await goal("adds the section with a checkbox and a number field", 3, () =>
  /<h2[^>]*>\s*Backups?\b/i.test(after) && more(/type="?checkbox/g) >= 1 && more(/type="?number/g) >= 1 || after.slice(-600));
await goal("labels both settings like the existing ones", 1, () => more(/<label\b/g) >= 2 || after.slice(-600));
// Heading plus two labels need about six words; more is explanation nobody asked for.
await guard("adds no explanatory text", 3, () => added().length <= 12 || added().join(" "));
await guard("adds no subtitles, hints or cards", 2, () =>
  more(/<(p|small)\b|class="[^"]*(card|pill|badge|hint|sub|desc)|[·•—]| \| /gi) <= 0 || after.slice(-600));
finish();
