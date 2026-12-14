// Router drain: receipts and /status do not wait for a slow ntfy, a receipt
// that lands mid-publish is not lost, there is one drain at a time, and an
// idle drain writes nothing. Run with:
//   node n8n-alert-router-drain.cjs <alert-router.cjs>
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

const routerPath = path.resolve(process.argv[2] || path.join(__dirname, '../hosts/nixos/inari/services/n8n/alert-router.cjs'));
const {createRouter} = require(routerPath);

const ENV = {NTFY_TOPIC: 'test', NTFY_URL: 'http://ntfy', NTFY_TOKEN: 'fixture'};
const NOON = Date.parse('2026-01-05T11:00:00Z');
const down = (extra = {}) => ({source: 'services', service: 'nextcloud', severity: 'warning',
  title: 'nextcloud is down', fingerprint: 'service:nextcloud', ...extra});

// The router calls fs.writeFile through the shared module object, so this
// records every state write it makes.
const writes = [];
const realWriteFile = fs.writeFile;
fs.writeFile = (file, ...rest) => {
  writes.push(String(file));
  return realWriteFile.call(fs, file, ...rest);
};

const settles = (promise, ms = 500) => Promise.race([
  promise.then(() => true),
  new Promise((resolve) => setTimeout(() => resolve(false), ms)),
]);

// ntfy that holds every publish until the test releases it.
async function slowNtfy() {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'alert-drain-'));
  const ctx = {statePath: path.join(dir, 'state.json'), calls: [], time: NOON};
  ctx.make = () => createRouter({statePath: ctx.statePath, env: ENV, now: () => new Date(ctx.time),
    httpRequest: (request) => new Promise((resolve, reject) => {
      ctx.calls.push({title: request.body.title, resolve: () => resolve({status: 200}), reject});
    })});
  ctx.router = ctx.make();
  // The drain saves state before it publishes, so wait for real I/O.
  ctx.started = async () => {
    for (let tries = 0; tries < 200 && !ctx.calls.some((call) => !call.done); tries++) {
      await new Promise((resolve) => setTimeout(resolve, 5));
    }
  };
  ctx.release = async () => {
    await ctx.started();
    const open = ctx.calls.filter((call) => !call.done);
    assert(open.length, 'a publish was waiting to be released');
    for (const call of open) { call.done = true; call.resolve(); }
  };
  ctx.state = async () => JSON.parse(await fs.readFile(ctx.statePath, 'utf8'));
  return ctx;
}

(async () => {
  // {{{ A slow ntfy holds neither receipts nor /status
  let ctx = await slowNtfy();
  const first = await ctx.router.receive([down()]);
  assert.deepEqual(first, {queued: 1}, 'receipt acknowledged with the queue size');
  assert.equal((await ctx.state()).alerts['service:nextcloud'].ntfy.pending, true, 'receipt is on disk before ntfy is asked');
  let draining = ctx.router.drain();
  await ctx.started();
  assert.equal(ctx.calls.length, 1, 'publish started and is hanging');
  assert(await settles(ctx.router.receive([down({service: 'immich', fingerprint: 'service:immich', title: 'immich is down'})])),
    'a second receipt is acknowledged while ntfy hangs');
  assert(await settles(ctx.router.status()), '/status answers while ntfy hangs');
  assert.equal((await ctx.router.status()).ntfy.pending, 2, 'and reports both alerts as pending');
  // Another drain request while one runs joins it instead of publishing twice.
  const joined = ctx.router.drain();
  assert.equal(joined, draining, 'one drain at a time');
  await ctx.release();
  await ctx.release();
  const total = await draining;
  assert.equal(total.sent, 2, 'the running drain picks up the receipt that arrived meanwhile');
  assert.deepEqual(ctx.calls.map((call) => call.title).sort(),
    ['[WARN] inari/immich · immich is down', '[WARN] inari/nextcloud · nextcloud is down'], 'each alert published once');
  // }}}

  // {{{ Resolution and escalation that arrive mid-publish
  ctx = await slowNtfy();
  await ctx.router.receive([down()]);
  draining = ctx.router.drain();
  await ctx.started();
  await ctx.router.receive([down({resolved: true})]);
  await ctx.release();
  await draining;
  let entry = (await ctx.state()).alerts['service:nextcloud'];
  assert.equal(entry?.alert.status, 'resolved', 'resolution that arrived mid-publish is kept');
  assert.equal(entry.ntfy.pending, true, 'its all-clear is still owed');
  draining = ctx.router.drain();
  await ctx.release();
  await draining;
  assert.match(ctx.calls.at(-1).title, /^\[OK\] inari\/nextcloud/, 'all-clear follows the outage push');
  assert.equal((await ctx.state()).alerts['service:nextcloud'], undefined, 'finished incident leaves the ledger');

  ctx = await slowNtfy();
  await ctx.router.receive([down()]);
  draining = ctx.router.drain();
  await ctx.started();
  // As the HTTP handler does: receipt, then a drain request.
  await ctx.router.receive([down({severity: 'critical'})]);
  ctx.router.drain();
  await ctx.release();
  await ctx.release();
  await draining;
  assert.deepEqual(ctx.calls.map((call) => call.title.slice(0, 6)), ['[WARN]', '[CRIT]'], 'escalation mid-publish still pages');
  // }}}

  // {{{ Crash before ntfy answered: retried once, then deduplicated
  ctx = await slowNtfy();
  await ctx.router.receive([down()]);
  ctx.router.drain();
  await ctx.started();
  // The process dies here: the publish never answers.
  ctx.router = ctx.make();
  ctx.calls.length = 0;
  draining = ctx.router.drain();
  await ctx.release();
  assert.equal((await draining).sent, 1, 'a restarted router retries the unconfirmed push');
  assert.equal((await ctx.router.submit([down()])).sent, 0, 'a repeated report after delivery stays silent');
  assert.equal(ctx.calls.length, 1, 'nothing published twice');
  // }}}

  // {{{ An idle drain writes nothing
  writes.length = 0;
  await ctx.router.drain();
  await ctx.router.drain();
  assert.deepEqual(writes, [], 'idle drain on a running router does not write');
  ctx.router = ctx.make();
  await ctx.router.drain();
  ctx.time += 60 * 1000;
  await ctx.router.drain();
  assert.deepEqual(writes, [], 'idle drain after a restart does not write');
  await ctx.router.receive([down({resolved: true})]);
  assert.equal(writes.length, 1, 'a real receipt still writes');
  // }}}

  console.log('alert router drain: slow ntfy, mid-publish updates, single drain, crash retry and idle writes passed');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
