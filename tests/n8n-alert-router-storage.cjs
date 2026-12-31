// Router while its disk is full or ntfy refuses: alerts still go out, the
// ledger survives in the runtime copy, and a burst does not turn into a retry
// storm. Also Grafana's own payload. Run with:
//   node n8n-alert-router-storage.cjs <alert-router.cjs>
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

const routerPath = path.resolve(process.argv[2] || path.join(__dirname, '../hosts/nixos/inari/services/n8n/alert-router.cjs'));
const {createRouter, fromGrafana} = require(routerPath);

const ENV = {NTFY_TOPIC: 'test', NTFY_URL: 'http://ntfy', NTFY_TOKEN: 'fixture'};
const MINUTE = 60 * 1000;
const down = (service, extra = {}) => ({source: 'services', service, severity: 'warning',
  title: `${service} is down`, fingerprint: `service:${service}`, ...extra});

// The router calls fs.writeFile through the shared module object.
const full = new Set();
const realWriteFile = fs.writeFile;
fs.writeFile = async (file, ...rest) => {
  if ([...full].some((directory) => String(file).startsWith(directory))) {
    throw Object.assign(new Error('ENOSPC: no space left on device'), {code: 'ENOSPC'});
  }
  return realWriteFile.call(fs, file, ...rest);
};
const errors = [];
console.error = (line) => errors.push(line);

async function harness(answer = () => ({status: 200})) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'alert-storage-'));
  const ctx = {disk: path.join(dir, 'disk'), run: path.join(dir, 'run'), time: Date.parse('2026-01-05T10:00:00Z'), requests: []};
  ctx.make = () => createRouter({statePath: path.join(ctx.disk, 'state.json'), runtimeStatePath: path.join(ctx.run, 'state.json'),
    env: ENV, now: () => new Date(ctx.time),
    httpRequest: async (request) => {
      ctx.requests.push(request);
      return answer(request, ctx.requests.length);
    }});
  ctx.router = ctx.make();
  ctx.onDisk = async () => JSON.parse(await fs.readFile(path.join(ctx.disk, 'state.json'), 'utf8'));
  ctx.titles = () => ctx.requests.map((request) => request.body.title);
  return ctx;
}

(async () => {
  // {{{ Full disk: delivered, deduplicated, kept across a restart, written back
  let ctx = await harness();
  await ctx.router.submit([down('nextcloud')]);
  full.add(ctx.disk);
  assert.equal((await ctx.router.submit([down('immich')])).sent, 1, 'alert is delivered while the disk is full');
  assert.deepEqual(ctx.requests.map((request) => request.headers.Cache), [undefined, 'no'], 'and ntfy is not asked to store it');
  await ctx.router.submit([down('immich'), down('nextcloud')]);
  assert.equal(ctx.requests.length, 2, 'repeats stay suppressed');
  assert.deepEqual((await ctx.router.status()).storage, {failing: true, lastError: 'ENOSPC'}, '/status names the fault');
  assert.equal(errors.filter((line) => /cannot write state/.test(line)).length, 1, 'logged once, not on every attempt');
  assert.equal((await ctx.onDisk()).alerts['service:immich'], undefined, 'the disk copy is the older one');
  assert.equal((await fs.stat(path.join(ctx.run, 'state.json'))).mode & 0o777, 0o600);
  ctx.router = ctx.make();
  await ctx.router.submit([down('immich')]);
  assert.equal(ctx.requests.length, 2, 'a restart while full reads the runtime copy');
  full.clear();
  await ctx.router.submit([]);
  assert.equal(typeof (await ctx.onDisk()).alerts['service:immich'].ntfy.lastSent, 'number', 'the next drain writes the ledger back without a new alert');
  assert.deepEqual((await ctx.router.status()).storage, {failing: false, lastError: null});
  await assert.rejects(fs.stat(path.join(ctx.run, 'state.json')), {code: 'ENOENT'}, 'runtime copy is gone, so it cannot go stale');
  // }}}

  // {{{ Neither place is writable
  ctx = await harness();
  full.add(ctx.disk).add(ctx.run);
  await ctx.router.submit([down('immich')]);
  await ctx.router.submit([down('immich')]);
  assert.equal(ctx.requests.length, 1, 'still delivered once, from memory');
  await ctx.router.submit([down('immich', {resolved: true})]);
  assert.match(ctx.titles().at(-1), /^\[OK\]/, 'and cleared');
  full.clear();
  // }}}

  // {{{ ntfy cannot write its cache
  ctx = await harness((request) => ({status: request.headers.Cache === 'no' ? 200 : 500}));
  assert.deepEqual(await ctx.router.submit([down('immich')]), {sent: 1, failed: 0, queued: 0}, 'delivered without the cache');
  await ctx.router.submit([]);
  assert.equal(ctx.requests.length, 2, 'and not retried');
  // }}}

  // {{{ ntfy's request limit
  let limited = true;
  ctx = await harness((_request, count) => ({status: limited && count > 1 ? 429 : 200}));
  const burst = ['a', 'b', 'c', 'd'].map((service) => down(service));
  await ctx.router.submit([...burst, down('zfs', {severity: 'critical'})]);
  assert.match(ctx.titles()[0], /^\[CRIT\]/, 'the critical alert goes first');
  assert.equal(ctx.requests.length, 2, 'the first refusal ends the pass');
  await ctx.router.submit([down('e')]);
  assert.equal(ctx.requests.length, 2, 'new receipts do not hammer ntfy during the pause');
  assert.equal((await ctx.router.status()).ntfy.pending, 5, 'nothing is lost');
  // Refused more often than the attempt limit: still no hour-long deferral.
  for (let minute = 1; minute <= 7; minute++) {
    ctx.time += MINUTE;
    await ctx.router.submit([]);
  }
  assert.equal(ctx.requests.length, 9, 'one attempt a minute');
  limited = false;
  ctx.time += MINUTE;
  assert.equal((await ctx.router.submit([])).sent, 1, 'the backlog follows as one push once ntfy accepts again');
  assert.equal((await ctx.router.status()).ntfy.pending, 0);
  // }}}

  // {{{ Grafana's payload
  const [fired] = fromGrafana({status: 'firing', alerts: [{status: 'firing', fingerprint: 'f1', startsAt: '2026-01-01T10:00:00Z',
    endsAt: '0001-01-01T00:00:00Z', valueString: '[ var=A value=1 ]',
    labels: {alertname: 'ZFS pool degraded', severity: 'critical', service: 'zfs', pool: 'raid5pool'}, annotations: {summary: 'degraded'}}]});
  assert.deepEqual([fired.host, fired.service, fired.severity, fired.occurredAt, fired.labels.pool, fired.message, fired.fingerprint],
    ['inari', 'zfs', 'critical', '2026-01-01T10:00:00Z', 'raid5pool', 'degraded', 'grafana:f1'], 'Grafana alert carries unified fields');
  const [cleared] = fromGrafana({status: 'resolved', alerts: [{status: 'resolved', fingerprint: 'f1', endsAt: '2026-01-01T11:00:00Z',
    labels: {alertname: 'Prometheus target down', job: 'loki', severity: 'page'}}]});
  assert.deepEqual([cleared.service, cleared.resolved, cleared.occurredAt, cleared.severity], ['loki', true, '2026-01-01T11:00:00Z', 'warning'],
    'scrape job names the service, all-clear has its end time, unknown severity does not page');
  assert.match(fromGrafana({})[0].title, /no alerts/);
  // }}}

  console.log('alert router storage: full disk, ntfy cache failure, request limit and Grafana payload passed');
})().catch((error) => {
  process.stderr.write(`${error.stack}\n`);
  process.exitCode = 1;
});
