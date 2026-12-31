// Router noise policy: sound levels, one push for a batch, forgotten
// producers, and the metrics the Lagebild and morning report read. Run with:
//   node n8n-alert-router-calm.cjs <alert-router.cjs>
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');

const routerPath = path.resolve(process.argv[2] || path.join(__dirname, '../hosts/nixos/inari/services/n8n/alert-router.cjs'));
const {createRouter} = require(routerPath);

const HOUR = 60 * 60 * 1000;
const down = (service, extra = {}) => ({source: 'grafana', service, severity: 'warning',
  title: `${service} is down`, fingerprint: `grafana:${service}`, ...extra});

async function harness(start, answer = () => ({status: 200})) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'alert-calm-'));
  const ctx = {time: Date.parse(start), pushes: []};
  ctx.router = createRouter({statePath: path.join(dir, 'state.json'), now: () => new Date(ctx.time),
    env: {NTFY_TOPIC: 'test', NTFY_URL: 'http://ntfy', NTFY_TOKEN: 'fixture', DASHBOARD_URL: 'https://lagebild'},
    httpRequest: async (request) => {
      const response = answer(request.body);
      if (response.status === 200) ctx.pushes.push(request.body);
      return response;
    }});
  return ctx;
}

(async () => {
  // {{{ Only critical rings
  let ctx = await harness('2026-01-05T10:00:00Z');
  await ctx.router.submit([down('zfs', {severity: 'critical'})]);
  await ctx.router.submit([down('immich')]);
  await ctx.router.submit([down('release', {severity: 'info'})]);
  await ctx.router.submit([down('immich', {resolved: true})]);
  await ctx.router.submit([down('zfs', {severity: 'critical', resolved: true})]);
  assert.deepEqual(ctx.pushes.map((push) => push.priority), [5, 3, 2, 2, 3]);
  // }}}

  // {{{ The night's warnings arrive as one push at 07:00
  ctx = await harness('2026-01-05T22:30:00Z');
  await ctx.router.submit(['a', 'b', 'c'].map((service) => down(service)));
  await ctx.router.submit([down('ups', {severity: 'critical'})]);
  assert.equal(ctx.pushes.length, 1, 'only the critical alert wakes anyone');
  ctx.time = Date.parse('2026-01-06T06:00:00Z');
  await ctx.router.submit([]);
  assert.equal(ctx.pushes.length, 2, 'three warnings, one push');
  assert.equal(ctx.pushes[1].title, '3 Meldungen, 3 offen');
  assert.equal(ctx.pushes[1].click, 'https://lagebild');
  for (const service of ['a', 'b', 'c']) assert.match(ctx.pushes[1].message, new RegExp(`inari/${service} · ${service} is down`));
  await ctx.router.submit([]);
  assert.equal(ctx.pushes.length, 2, 'every bundled alert counts as delivered');
  await ctx.router.submit([down('a', {resolved: true}), down('b', {resolved: true})]);
  assert.equal(ctx.pushes.length, 4, 'and gets its own all-clear');

  ctx = await harness('2026-01-05T10:00:00Z');
  await ctx.router.submit(Array.from({length: 60}, (_, i) => down(`s${i}`, {title: 'x'.repeat(200)})));
  assert.equal(ctx.pushes.length, 1);
  assert.match(ctx.pushes[0].message, /… und 45 weitere$/);
  assert(Buffer.byteLength(ctx.pushes[0].message) < 4096, "fits ntfy's message limit");

  // One alert ntfy rejects does not hold the rest of its batch back.
  ctx = await harness('2026-01-05T10:00:00Z', (body) => ({status: `${body.title}${body.message}`.includes('poison') ? 400 : 200}));
  await ctx.router.submit(['a', 'b', 'c', 'poison'].map((service) => down(service)));
  await ctx.router.submit([]);
  assert.equal(ctx.pushes.length, 3, 'the others are sent on their own');
  // }}}

  // {{{ A rule that no longer exists
  ctx = await harness('2026-01-05T10:00:00Z');
  await ctx.router.submit([down('gone', {severity: 'critical'}), down('kept')]);
  for (let day = 1; day <= 3; day++) {
    ctx.time += 24 * HOUR;
    await ctx.router.submit([down('kept')]);
  }
  assert.equal((await ctx.router.status()).open, 1, 'a state nobody has reported for two days is dropped');
  const reminders = ctx.pushes.filter((push) => push.title.includes('gone')).length;
  ctx.time += 24 * HOUR;
  await ctx.router.submit([down('kept')]);
  assert.equal(ctx.pushes.filter((push) => push.title.includes('gone')).length, reminders, 'and reminds nobody');
  // }}}

  // {{{ Metrics
  ctx = await harness('2026-01-05T10:00:00Z');
  await ctx.router.submit([down('immich', {title: 'a "quoted" \\ title'}), down('run', {event: true})]);
  const metrics = await ctx.router.metrics();
  assert.match(metrics, /^yomi_alert_open_since_seconds\{host="inari",service="immich",severity="warning",title="a \\"quoted\\" \\\\ title"\} 1767607200$/m);
  assert(!/service="run"/.test(metrics), 'an event is not an open problem');
  assert.match(metrics, /^yomi_alert_pushes_total\{kind="warning"\} 2$/m);
  // }}}

  console.log('alert router calm: sound levels, bundles, orphans and metrics passed');
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
