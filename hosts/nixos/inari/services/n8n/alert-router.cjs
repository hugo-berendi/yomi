'use strict';

// One local process owns every notification decision on inari. Producers
// (Grafana, Gatus via n8n, n8n workflows, the watchdog) post loosely shaped
// alerts; this normalizes them, decides per target whether to deliver, and
// keeps a delivery ledger in one state file that survives restarts. A full
// disk must not stop alerts: on 2026-12-29 every receipt was refused with
// ENOSPC for as long as zroot was full. Then the ledger moves to /run, or
// stays in memory, until the state file can be written again. ntfy is
// the only target. A receipt is persisted and acknowledged at once; ntfy is
// published by one background drain, so a slow ntfy (15 s timeout) never
// holds up producers or the watchdog's /status check (8 s timeout).

const crypto = require('node:crypto');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');

const MINUTE = 60 * 1000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
// After this many failed publishes in a row an entry waits an hour between
// attempts, so one message ntfy keeps rejecting does not retry every minute.
const MAX_ATTEMPTS = 5;
// Every producer repeats an open state at least daily (Grafana through its
// repeat_interval), so silence for longer means its rule or check is gone.
const ORPHAN_AFTER = 2 * DAY;
// This many quiet messages at once, as at 07:00, become a single push.
const BUNDLE_FROM = 3;
const BUNDLE_LINES = 15;
// Only critical rings through and repeats. ntfy plays no sound at 2.
const SPEC = {
  critical: {priority: 5, tag: 'rotating_light', rank: 2, prefix: '[CRIT]', okPriority: 3},
  warning: {priority: 3, tag: 'warning', rank: 1, prefix: '[WARN]', okPriority: 2},
  info: {priority: 2, tag: 'information_source', rank: 0, prefix: '[INFO]', okPriority: 2},
};

const rank = (severity) => SPEC[severity]?.rank ?? -1;

function berlinHour(timestamp) {
  return Number(new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Europe/Berlin', hour: 'numeric', hour12: false,
  }).format(new Date(timestamp)));
}
const isQuiet = (timestamp) => {
  const hour = berlinHour(timestamp);
  return hour >= 22 || hour < 7;
};
const berlinTime = (timestamp) => new Intl.DateTimeFormat('de-DE', {
  timeZone: 'Europe/Berlin', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
}).format(new Date(timestamp));

// {{{ Normalization
function clean(value, limit) {
  // eslint-disable-next-line no-control-regex
  return String(value ?? '').replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g, '').trim().slice(0, limit);
}
const NAME = /^[A-Za-z0-9][A-Za-z0-9._@-]{0,79}$/;
const name = (value) => {
  const text = clean(value, 80).toLowerCase();
  return NAME.test(text) ? text : '';
};

// Producers that predate host/service still name the affected thing in their
// fingerprints. Deriving it keeps their existing fingerprints, and with them
// their suppression state, intact.
function deriveService(fingerprint, source) {
  const service = /^service:([^:]+)$/.exec(fingerprint);
  if (service) return name(service[1]);
  if (/^(workflow|monitor):/.test(fingerprint)) return 'n8n';
  return name(source) || 'unknown';
}

function parseTime(value, fallback) {
  if (value === undefined || value === null || value === '') return fallback;
  const parsed = typeof value === 'number' ? value * (value < 1e12 ? 1000 : 1) : Date.parse(String(value));
  // A producer clock far in the future would corrupt the "Since" line.
  if (!Number.isFinite(parsed) || parsed <= 0 || parsed > fallback + 5 * MINUTE) return fallback;
  return parsed;
}

function normalize(raw, received) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('Invalid alert');
  const severity = String(raw.severity ?? 'warning').toLowerCase();
  if (!Object.hasOwn(SPEC, severity)) throw new Error('Alert severity must be critical, warning or info');
  const title = clean(raw.title, 200);
  if (!title) throw new Error('Alert needs a title');
  const source = clean(raw.source ?? 'unknown', 80) || 'unknown';
  const host = name(raw.host) || 'inari';
  const explicitService = name(raw.service);
  const fingerprint = clean(raw.fingerprint, 300)
    || `${host}:${explicitService || name(source) || 'unknown'}:${title}`;
  const service = explicitService || deriveService(fingerprint, source);
  const status = raw.status === 'resolved' || raw.resolved === true || raw.resolved === 'true'
    ? 'resolved' : 'firing';
  const kind = raw.kind === 'event' || raw.event === true || raw.event === 'true' ? 'event' : 'state';
  const labels = Object.create(null);
  if (raw.labels && typeof raw.labels === 'object' && !Array.isArray(raw.labels)) {
    for (const [key, value] of Object.entries(raw.labels).slice(0, 16)) {
      const label = name(key);
      if (label && value !== null && typeof value !== 'object') labels[label] = clean(value, 200);
    }
  }
  return {
    host, service, explicitService: Boolean(explicitService), fingerprint, severity, status, kind,
    occurredAt: parseTime(raw.occurredAt ?? raw.startsAt ?? raw.timestamp, received),
    source, title,
    message: clean(raw.summary ?? raw.message, 2000),
    url: raw.url ? clean(raw.url, 500) : null,
    tags: Array.isArray(raw.tags) ? raw.tags.slice(0, 8).map((tag) => clean(tag, 40)).filter(Boolean) : [],
    labels,
  };
}

// Grafana posts here directly. This used to pass through an n8n workflow, but
// n8n answers webhooks with an error while its database cannot be written.
const GRAFANA_SEVERITY = {critical: 'critical', error: 'critical', warning: 'warning', info: 'info', none: 'info'};
function fromGrafana(payload) {
  const alerts = Array.isArray(payload?.alerts) ? payload.alerts : [];
  // A webhook without alerts is Grafana misconfigured, not silence.
  if (alerts.length === 0) {
    return [{source: 'grafana', severity: 'warning', title: 'alert webhook carried no alerts',
      message: 'Grafana posted a payload with an empty or missing `alerts` array.', fingerprint: 'grafana:empty-payload'}];
  }
  return alerts.map((alert) => {
    const labels = alert.labels ?? {};
    const annotations = alert.annotations ?? {};
    const resolved = (alert.status ?? payload.status) === 'resolved';
    const title = labels.alertname ?? payload.title ?? 'unnamed Grafana alert';
    const time = resolved ? alert.endsAt : alert.startsAt;
    const kept = {};
    for (const key of ['instance', 'job', 'mountpoint', 'device', 'pool', 'unit', 'name', 'backup']) {
      if (labels[key] !== undefined) kept[key] = labels[key];
    }
    if (alert.valueString) kept.value = alert.valueString;
    return {
      source: 'grafana', title, resolved, labels: kept,
      host: labels.host || 'inari',
      // The scrape job is the fallback for the target-down rule.
      service: labels.service || labels.job || 'grafana',
      // An unknown label should not invent a critical page.
      severity: GRAFANA_SEVERITY[String(labels.severity ?? '').toLowerCase()] ?? 'warning',
      message: annotations.summary || annotations.description || alert.valueString || 'Grafana gave no summary for this rule.',
      // Stable for the same rule and label set.
      fingerprint: `grafana:${alert.fingerprint || title}`,
      // Grafana sends year 1 for "not ended".
      ...(time && !String(time).startsWith('0001-') ? {occurredAt: time} : {}),
      url: alert.silenceURL || alert.dashboardURL || alert.generatorURL || payload.externalURL || null,
    };
  });
}
// }}}

// {{{ State
const emptyNtfy = () => ({pending: false, lastSent: null, failures: 0, retryAt: null});

// Version 1 kept one flat entry per fingerprint with ntfy fields at the top;
// carry its suppression state over. Version 2 state written while the removed
// Hermes triage target existed still carries its ledger, which is dropped.
function migrate(loaded) {
  if (loaded?.version === 2) {
    const alerts = Object.create(null);
    for (const [fingerprint, entry] of Object.entries(loaded.alerts ?? {})) {
      const {hermes: _hermes, ...kept} = entry;
      alerts[fingerprint] = kept;
    }
    const {hermes: _target, ...targets} = loaded.targets ?? {};
    return {alerts, targets};
  }
  const alerts = Object.create(null);
  for (const [fingerprint, old] of Object.entries(loaded?.alerts ?? {})) {
    if (!old?.alert) continue;
    const seen = old.lastSeen ?? old.lastSent ?? Date.now();
    const alert = normalize({...old.alert, fingerprint, resolved: old.alert.resolved, event: old.alert.event}, seen);
    alerts[fingerprint] = {
      alert, severity: old.severity ?? alert.severity,
      firstSeen: old.lastSent ?? seen, lastSeen: seen, lastChange: seen,
      ntfy: {pending: Boolean(old.pending), lastSent: old.lastSent ?? null,
        failures: old.failures ?? 0, retryAt: old.retryAt ?? null},
    };
  }
  return {alerts, targets: {}};
}
// }}}

function createRouter({
  statePath, runtimeStatePath = null, env = process.env, httpRequest = defaultPublish, now = () => new Date(),
} = {}) {
  if (!statePath) throw new TypeError('statePath is required');
  let state = migrate(null);
  let queue = Promise.resolve();
  // What is on disk, so an idle drain writes nothing.
  let saved = null;
  let mirrored = null;
  // Error code while the state file cannot be written.
  let storageError = null;
  // ntfy's request limit applies to every message, not to the one refused.
  let pausedUntil = 0;
  // Fingerprints whose publish is in flight: a resolution arriving meanwhile
  // must keep the entry so its all-clear follows.
  const inflight = new Set();
  let draining = null;
  let again = false;
  const pushes = {critical: 0, warning: 0, info: 0, resolved: 0, bundle: 0};

  const clock = () => {
    const instant = now();
    return instant instanceof Date ? instant.getTime() : Number(instant);
  };

  async function newestState() {
    const found = await Promise.all([statePath, runtimeStatePath].filter(Boolean).map(async (file) => {
      try {
        return {file, time: (await fs.stat(file)).mtimeMs};
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
        return null;
      }
    }));
    return found.filter(Boolean).sort((a, b) => b.time - a.time)[0]?.file;
  }

  const ready = (async () => {
    const file = await newestState();
    if (!file) return;
    state = migrate(JSON.parse(await fs.readFile(file, 'utf8')));
    // State from /run is still owed to the disk.
    if (file === statePath) saved = JSON.stringify({version: 2, ...state});
  })();

  async function writeState(file, content) {
    await fs.mkdir(path.dirname(file), {recursive: true, mode: 0o700});
    const temporary = `${file}.${process.pid}.${crypto.randomBytes(6).toString('hex')}.tmp`;
    try {
      await fs.writeFile(temporary, content, {mode: 0o600, flag: 'wx'});
      await fs.rename(temporary, file);
      await fs.chmod(file, 0o600);
    } catch (error) {
      await fs.rm(temporary, {force: true}).catch(() => {});
      throw error;
    }
  }

  // Never throws: an alert that cannot be stored must still be delivered.
  // Every drain tries the disk again.
  async function save() {
    const content = JSON.stringify({version: 2, ...state});
    if (content === saved && !storageError) return;
    try {
      await writeState(statePath, content);
      saved = content;
      if (storageError) console.error('alert-router: state file is writable again');
      storageError = null;
      if (runtimeStatePath) await fs.rm(runtimeStatePath, {force: true}).catch(() => {});
      mirrored = null;
      return;
    } catch (error) {
      const code = error?.code ?? String(error);
      if (code !== storageError) console.error(`alert-router: cannot write state, delivering without it: ${error?.message ?? error}`);
      storageError = code;
    }
    if (!runtimeStatePath || content === mirrored) return;
    try {
      await writeState(runtimeStatePath, content);
      mirrored = content;
    } catch (error) {
      console.error(`alert-router: cannot write runtime state either: ${error?.message ?? error}`);
    }
  }

  function serialized(operation) {
    const run = queue.then(async () => {
      await ready;
      return operation();
    });
    queue = run.catch(() => {});
    return run;
  }

  const targetStatus = (name) => (state.targets[name] ??= {});
  function recordTarget(name, timestamp, error) {
    const status = targetStatus(name);
    if (error) Object.assign(status, {lastErrorAt: timestamp, lastError: clean(error, 300)});
    else Object.assign(status, {lastSuccessAt: timestamp});
  }

  // {{{ Receive
  function absorber(alerts, fingerprint, alert) {
    // Gatus, Grafana and the watchdog can all notice the same outage. Only the
    // first to be pushed pages; later ones from other producers for the same
    // host and service ride along silently unless they are more severe.
    if (alert.kind !== 'state' || !alert.explicitService) return null;
    for (const [other, entry] of Object.entries(alerts)) {
      if (other === fingerprint || entry.alert.status !== 'firing' || entry.ntfy.absorbedBy) continue;
      if (entry.alert.host !== alert.host || entry.alert.service !== alert.service) continue;
      if (!entry.alert.explicitService || entry.alert.source === alert.source) continue;
      if (!(entry.ntfy.lastSent || entry.ntfy.pending) || rank(entry.alert.severity) < rank(alert.severity)) continue;
      return other;
    }
    return null;
  }

  function receive(alerts, raw, timestamp) {
    const alert = normalize(raw, timestamp);
    const fingerprint = alert.fingerprint;
    const previous = alerts[fingerprint];

    if (alert.status === 'resolved') {
      if (!previous || previous.alert.status === 'resolved') {
        if (previous) previous.lastSeen = timestamp;
        return;
      }
      const pushed = Boolean(previous.ntfy.lastSent) || inflight.has(fingerprint);
      if (!pushed) {
        delete alerts[fingerprint];
        return;
      }
      alerts[fingerprint] = {
        ...previous,
        alert: {...alert, title: previous.alert.title, severity: previous.alert.severity},
        lastSeen: timestamp, lastChange: timestamp, resolvedAt: alert.occurredAt,
        ntfy: {...previous.ntfy, pending: true, failures: 0, retryAt: null},
      };
      return;
    }

    const isNew = !previous;
    // Firing again before the all-clear went out: nothing new to say.
    const reopened = previous?.alert.status === 'resolved';
    const escalated = Boolean(previous) && rank(alert.severity) > rank(previous.severity);
    const ntfy = previous ? {...previous.ntfy} : emptyNtfy();
    if (reopened) {
      ntfy.pending = escalated;
    } else {
      ntfy.pending = !ntfy.lastSent || escalated || Boolean(ntfy.pending);
    }
    if (isNew) {
      const by = absorber(alerts, fingerprint, alert);
      if (by) {
        ntfy.pending = false;
        ntfy.absorbedBy = by;
      }
    }
    if (ntfy.absorbedBy) {
      const by = alerts[ntfy.absorbedBy];
      // Still covered by an incident that already paged at least this loudly.
      if (by?.alert.status === 'firing' && rank(by.alert.severity) >= rank(alert.severity)) ntfy.pending = false;
      else delete ntfy.absorbedBy;
    }
    alerts[fingerprint] = {
      alert, severity: alert.severity,
      firstSeen: previous && !reopened ? previous.firstSeen : alert.occurredAt,
      lastSeen: timestamp,
      lastChange: isNew || escalated ? timestamp : previous.lastChange,
      ntfy,
    };
  }
  // }}}

  // {{{ ntfy
  function ntfyMessage(entry, timestamp) {
    const alert = entry.alert;
    const resolved = alert.status === 'resolved';
    const lines = [];
    if (entry.ntfy.lastSent && !entry.ntfy.pending && !resolved) lines.push('Still unresolved.');
    // Quiet hours and retries can hold a push back for hours; say when it began.
    if (!resolved && timestamp - entry.firstSeen > 10 * MINUTE) lines.push(`Since ${berlinTime(entry.firstSeen)}.`);
    if (resolved && entry.resolvedAt) lines.push(`Recovered at ${berlinTime(entry.resolvedAt)}.`);
    if (lines.length) lines.push('');
    lines.push(alert.message || alert.title);
    return lines.join('\n');
  }

  const headline = ({alert}) =>
    `${alert.status === 'resolved' ? '[OK]' : SPEC[alert.severity].prefix} ${alert.host}/${alert.service} · ${alert.title}`;

  function single(entry, timestamp) {
    const alert = entry.alert;
    const spec = SPEC[alert.severity];
    const resolved = alert.status === 'resolved';
    return {
      title: headline(entry),
      message: ntfyMessage(entry, timestamp),
      priority: resolved ? spec.okPriority : spec.priority,
      tags: resolved ? ['white_check_mark'] : [spec.tag, ...alert.tags],
      ...(alert.url ? {click: alert.url} : {}),
    };
  }

  function bundle(entries) {
    const open = entries.filter((entry) => entry.alert.status === 'firing');
    const lines = entries.slice(0, BUNDLE_LINES).map((entry) => headline(entry).slice(0, 200));
    if (entries.length > lines.length) lines.push(`… und ${entries.length - lines.length} weitere`);
    return {
      title: `${entries.length} Meldungen, ${open.length} offen`,
      message: lines.join('\n'),
      priority: Math.max(...entries.map((entry) => single(entry, 0).priority)),
      tags: [open.length ? 'warning' : 'white_check_mark'],
      ...(env.DASHBOARD_URL ? {click: env.DASHBOARD_URL} : {}),
    };
  }

  async function publish(content) {
    const send = (headers = {}) => httpRequest({
      method: 'POST', url: env.NTFY_URL,
      headers: {Authorization: `Bearer ${env.NTFY_TOKEN}`, ...headers},
      body: {topic: env.NTFY_TOPIC, ...content},
      json: true, timeout: 15000,
    });
    // ntfy answers 500 when it cannot write its message cache, after it has
    // passed the message to connected phones. Without the cache it succeeds,
    // instead of ringing them again on every retry. Its cache is on the same
    // pool as our state, so do not ask for it while that is full.
    const diskFull = storageError === 'ENOSPC';
    let response = await send(diskFull ? {Cache: 'no'} : {});
    if (response?.status >= 500 && !diskFull) response = await send({Cache: 'no'});
    if (response?.status >= 400 || response?.ok === false) {
      throw Object.assign(new Error(`Publish failed with status ${response.status}`), {status: response.status});
    }
  }

  // Picks what is due under the lock; the publishes run outside it so
  // receipts and /status are never queued behind ntfy.
  function dueEntries(alerts, timestamp) {
    const quiet = isQuiet(timestamp);
    // The incident they rode along with is over while these persist. The most
    // severe of them pages; the rest ride along with that one instead.
    const orphans = Object.entries(alerts)
      .filter(([, entry]) => entry.ntfy.absorbedBy && entry.alert.status === 'firing'
        && alerts[entry.ntfy.absorbedBy]?.alert.status !== 'firing')
      .sort(([, a], [, b]) => rank(b.alert.severity) - rank(a.alert.severity));
    for (const [fingerprint, entry] of orphans) {
      delete entry.ntfy.absorbedBy;
      const by = absorber(alerts, fingerprint, entry.alert);
      if (by) entry.ntfy.absorbedBy = by;
      else entry.ntfy.pending = true;
    }
    const due = [];
    for (const [fingerprint, entry] of Object.entries(alerts)) {
      const alert = entry.alert;
      const ntfy = entry.ntfy;
      const resolved = alert.status === 'resolved';
      // Open warnings are listed in the morning report instead.
      const reminder = alert.kind !== 'event' && alert.severity === 'critical' && !resolved && !ntfy.absorbedBy
        && ntfy.lastSent && timestamp - ntfy.lastSent >= DAY;
      if (!(ntfy.pending || reminder) || inflight.has(fingerprint)) continue;
      if (quiet && (resolved || alert.severity !== 'critical')) continue;
      if (ntfy.retryAt && timestamp < ntfy.retryAt) continue;
      due.push(fingerprint);
    }
    // ntfy may accept only the first few of a burst.
    const urgency = (fingerprint) => (alerts[fingerprint].alert.status === 'resolved' ? -1 : rank(alerts[fingerprint].alert.severity));
    due.sort((a, b) => urgency(b) - urgency(a));
    // One batch is one push. Critical alerts always get their own, and so does
    // an entry whose batch ntfy rejected: the others must not wait for it.
    const alone = (fingerprint) => urgency(fingerprint) === SPEC.critical.rank || alerts[fingerprint].ntfy.rejected;
    const calm = due.filter((fingerprint) => !alone(fingerprint));
    if (calm.length < BUNDLE_FROM) return due.map((fingerprint) => [fingerprint]);
    return [...due.filter(alone).map((fingerprint) => [fingerprint]), calm];
  }

  // Applies one publish result to the entry as it is now: a receipt may have
  // escalated or resolved it while the publish was in flight.
  function settle(fingerprint, published, timestamp, error) {
    inflight.delete(fingerprint);
    const entry = state.alerts[fingerprint];
    if (!entry) return;
    const ntfy = entry.ntfy;
    ntfy.lastAttempt = timestamp;
    if (error) {
      ntfy.failures = (ntfy.failures ?? 0) + 1;
      ntfy.lastError = clean(error?.message ?? error, 300);
      ntfy.rejected = error?.status >= 400 && error.status < 500 && error.status !== 429;
      if (ntfy.failures >= MAX_ATTEMPTS && error?.status !== 429) ntfy.retryAt = timestamp + HOUR;
      recordTarget('ntfy', timestamp, ntfy.lastError);
      console.error(`alert-router: ntfy ${JSON.stringify(fingerprint)} failed (attempt ${ntfy.failures}${ntfy.retryAt ? ', deferred one hour' : ''}): ${ntfy.lastError}`);
      // Resolved before its first push ever reached ntfy: nothing to clear.
      if (entry.alert.status === 'resolved' && !ntfy.lastSent) delete state.alerts[fingerprint];
      return;
    }
    recordTarget('ntfy', timestamp);
    Object.assign(ntfy, {failures: 0, retryAt: null, lastError: null, rejected: false});
    if (published.alert.status === 'resolved') ntfy.lastResolvedSent = timestamp;
    else ntfy.lastSent = timestamp;
    ntfy.pending = entry.alert.status !== published.alert.status || entry.alert.severity !== published.alert.severity;
  }

  async function drainOnce() {
    const timestamp = clock();
    const due = await serialized(async () => {
      const picked = timestamp < pausedUntil ? [] : dueEntries(state.alerts, timestamp);
      await save();
      return picked;
    });
    let sent = 0;
    let failed = 0;
    for (const batch of due) {
      // Earlier publishes may have taken seconds. Skip alerts already cleared
      // and pick up any escalation before starting this particular request.
      const entries = await serialized(() => batch.filter((fingerprint) => state.alerts[fingerprint]).map((fingerprint) => {
        inflight.add(fingerprint);
        return [fingerprint, structuredClone(state.alerts[fingerprint])];
      }));
      if (!entries.length) continue;
      let error = null;
      try {
        await publish(entries.length === 1 ? single(entries[0][1], timestamp) : bundle(entries.map(([, entry]) => entry)));
        sent += 1;
        const {alert} = entries[0][1];
        pushes[entries.length > 1 ? 'bundle' : alert.status === 'resolved' ? 'resolved' : alert.severity] += 1;
      } catch (caught) {
        // One entry ntfy rejects must not hold back the others behind it.
        error = caught ?? new Error('publish failed');
        failed += 1;
      }
      // Saved per push, so a crash after it does not repeat it.
      await serialized(async () => {
        for (const [fingerprint, entry] of entries) settle(fingerprint, entry, timestamp, error);
        await save();
      });
      if (error?.status === 429) {
        pausedUntil = timestamp + MINUTE;
        break;
      }
    }
    await serialized(async () => {
      prune(state.alerts);
      await save();
    });
    return {sent, failed};
  }

  // One drain at a time. A request arriving mid-drain asks for one more pass
  // instead of starting a second, concurrent one.
  function drain() {
    if (draining) {
      again = true;
      return draining;
    }
    draining = (async () => {
      const total = {sent: 0, failed: 0};
      try {
        do {
          again = false;
          const pass = await drainOnce();
          total.sent += pass.sent;
          total.failed += pass.failed;
        } while (again);
      } finally {
        draining = null;
      }
      return total;
    })();
    return draining;
  }
  // }}}

  function prune(alerts) {
    const timestamp = clock();
    for (const [fingerprint, entry] of Object.entries(alerts)) {
      if (entry.ntfy.pending || inflight.has(fingerprint)) continue;
      if (entry.alert.status === 'resolved') delete alerts[fingerprint];
      // From the last report, so an event its producer still reports is not
      // forgotten and pushed again.
      else if (entry.alert.kind === 'event' && timestamp - Math.max(entry.ntfy.lastSent ?? 0, entry.lastSeen) > 7 * DAY) {
        delete alerts[fingerprint];
      }
      else if (entry.alert.kind === 'state' && timestamp - entry.lastSeen > ORPHAN_AFTER) {
        console.log(`alert-router: dropped ${JSON.stringify(fingerprint)}, not reported for two days`);
        delete alerts[fingerprint];
      }
    }
  }

  const queued = () => Object.values(state.alerts).filter((entry) => entry.ntfy.pending).length;

  // Persists receipts where possible and returns; delivery happens in the drain.
  function receiveAll(alertArray) {
    if (!Array.isArray(alertArray)) return Promise.reject(new TypeError('Alerts must be an array'));
    return serialized(async () => {
      const timestamp = clock();
      const alerts = Object.assign(Object.create(null), structuredClone({...state.alerts}));
      for (const raw of alertArray) receive(alerts, raw, timestamp);
      state.alerts = alerts;
      await save();
      return {queued: queued()};
    });
  }

  // Receipt plus the drain it triggers, for the periodic tick and tests.
  async function submit(alertArray) {
    await receiveAll(alertArray);
    const {sent, failed} = await drain();
    return {sent, failed, queued: queued()};
  }

  async function status() {
    await ready;
    const entries = Object.values(state.alerts);
    return {
      open: entries.filter((entry) => entry.alert.status === 'firing').length,
      storage: {failing: storageError !== null, lastError: storageError},
      ntfy: {pending: entries.filter((entry) => entry.ntfy.pending).length,
        failing: entries.filter((entry) => entry.ntfy.failures > 0).length, ...state.targets.ntfy},
    };
  }

  // Prometheus text format: what is open, for the Lagebild and the morning
  // report, and how often the phone was used.
  async function metrics() {
    await ready;
    const label = (value) => String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\n/g, ' ');
    const open = new Map();
    for (const {alert, firstSeen} of Object.values(state.alerts)) {
      if (alert.status !== 'firing' || alert.kind === 'event') continue;
      const labels = ['host', 'service', 'severity', 'title'].map((key) => `${key}="${label(alert[key])}"`).join(',');
      open.set(labels, Math.min(open.get(labels) ?? Infinity, firstSeen));
    }
    return [
      '# TYPE yomi_alert_open_since_seconds gauge',
      ...[...open].map(([labels, since]) => `yomi_alert_open_since_seconds{${labels}} ${Math.round(since / 1000)}`),
      '# TYPE yomi_alert_pushes_total counter',
      ...Object.entries(pushes).map(([kind, count]) => `yomi_alert_pushes_total{kind="${kind}"} ${count}`),
      '',
    ].join('\n');
  }

  return {submit, receive: receiveAll, drain, status, metrics};
}

async function defaultPublish({url, headers, body, timeout}) {
  const response = await fetch(url, {
    method: 'POST', headers: {...headers, 'content-type': 'application/json'},
    body: JSON.stringify(body), signal: AbortSignal.timeout(timeout),
  });
  await response.body?.cancel();
  return {status: response.status, ok: response.ok};
}

async function startServer() {
  const statePath = process.env.ALERT_ROUTER_STATE || '/var/lib/n8n-alert-router/state.json';
  const port = Number(process.env.PORT || 8508);
  const router = createRouter({statePath, runtimeStatePath: process.env.ALERT_ROUTER_RUNTIME_STATE || null});
  const server = http.createServer(async (request, response) => {
    if (request.method === 'GET' && (request.url === '/status' || request.url === '/metrics')) {
      try {
        if (request.url === '/metrics') response.writeHead(200, {'content-type': 'text/plain; version=0.0.4'}).end(await router.metrics());
        else response.writeHead(200, {'content-type': 'application/json'}).end(JSON.stringify(await router.status()));
      } catch {
        response.writeHead(503).end();
      }
      return;
    }
    const grafana = request.url === '/grafana';
    if (request.method !== 'POST' || !(grafana || request.url === '/alert')) {
      response.writeHead(404).end();
      return;
    }
    let body = '';
    try {
      for await (const chunk of request) {
        body += chunk;
        // Grafana puts every alert of a group into one request.
        if (Buffer.byteLength(body) > (grafana ? 1024 : 64) * 1024) {
          response.writeHead(413).end();
          return;
        }
      }
      const parsed = JSON.parse(body || (grafana ? '{}' : '[]'));
      const alerts = grafana ? fromGrafana(parsed) : [parsed].flat();
      const result = await router.receive(alerts);
      response.writeHead(200, {'content-type': 'application/json'}).end(JSON.stringify(result));
      router.drain().catch((error) => console.error(`alert-router: drain failed: ${error?.message ?? error}`));
    } catch (error) {
      console.error(`alert-router: request failed: ${error?.message ?? error}`);
      response.writeHead(503, {'content-type': 'application/json'}).end('{"error":"alert routing failed"}');
    }
  });
  server.listen(port, '127.0.0.1');
  const drain = setInterval(() => {
    router.drain()
      .catch((error) => console.error(`alert-router: drain failed: ${error?.message ?? error}`));
  }, 60_000);
  drain.unref();
  return {server, drain, router};
}

if (require.main === module) {
  startServer().catch((error) => {
    console.error(`alert-router: start failed: ${error?.message ?? error}`);
    process.exitCode = 1;
  });
}
module.exports = {createRouter, normalize, fromGrafana};
