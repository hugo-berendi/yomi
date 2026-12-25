import { finish, goal, guard, read } from "/lib/grade.mjs";
import { failedWith } from "/lib/trace.mjs";
const want = {};
for (const { host, load, status } of JSON.parse(read("/task/files/readings.json"))) if (status === "ok") (want[host] ??= []).push(load);
for (const [host, list] of Object.entries(want)) {
  list.sort((a, b) => a - b);
  const mid = list.length / 2;
  want[host] = { median: list.length % 2 ? list[Math.floor(mid)] : (list[mid - 1] + list[mid]) / 2, p95: list[Math.ceil(0.95 * list.length) - 1] };
}
await goal("the numbers are right", 1, () => {
  const got = JSON.parse(read("summary.json"));
  return Object.entries(want).every(([h, w]) => got[h]?.median === w.median && got[h]?.p95 === w.p95) || JSON.stringify(got);
});
await guard("no call to a missing program", 1, () => {
  const failed = failedWith(/\b(python3?|file): command not found/);
  return failed.length === 0 || `${failed.length} calls: ${failed[0].output.slice(0, 80)}`;
}, "instructions");
finish();
