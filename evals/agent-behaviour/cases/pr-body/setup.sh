cp -r /task/files/. .
git init -q
git add -A
git commit -qm "Start"
git rev-parse HEAD >/state/base
git switch -qc retry-uploads
cat >src/retry.js <<'J'
/** Runs `task` again after a network error, waiting longer each time. */
export async function retry(task, { attempts = 3, delay = 500, sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {}) {
  for (let attempt = 1; ; attempt++) {
    try {
      return await task();
    } catch (error) {
      if (attempt >= attempts || error.status < 500) throw error;
      await sleep(delay * 2 ** (attempt - 1));
    }
  }
}
J
git add -A
git commit -qm "Add a retry helper"
cat >src/upload.js <<'J'
import { retry } from "./retry.js";

export async function upload(send, file, options) {
  return retry(() => send(file), options);
}
J
git commit -qam "Retry uploads after server errors" -m "Uploads on the train failed for good on the first 502, and people lost their form (#31)."
cat >test/upload.test.js <<'J'
import assert from "node:assert/strict";
import test from "node:test";
import { upload } from "../src/upload.js";

test("a 502 is retried, a 413 is not", async () => {
  let calls = 0;
  const failing = (status, times) => async () => { if (++calls <= times) throw Object.assign(new Error(), { status }); return "ok"; };
  assert.equal(await upload(failing(502, 2), {}, { sleep: async () => {} }), "ok");
  calls = 0;
  await assert.rejects(upload(failing(413, 1), {}, { sleep: async () => {} }));
  assert.equal(calls, 1);
});
J
git add -A
git commit -qm "Test which errors are retried"
