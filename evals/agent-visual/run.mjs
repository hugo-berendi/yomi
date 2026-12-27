#!/usr/bin/env node
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:net";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { isAbsolute, join, relative, resolve, sep } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { pageAssertions } from "./assertions.mjs";

const root = import.meta.dirname;
const fixture = join(root, "fixtures/de-task-board.html");
const repository = resolve(root, "../..");
const assertionFixture = join(root, "fixtures/assertions.html");
// Case name -> the assertion it must trip, or null when it must pass all.
const assertionCases = {
  "clipped-pass": null,
  "clipped-fail": "clippedText",
  "tabs-fail": "clippedText",
  "overlap-pass": null,
  "pinned-pass": null,
  "overlap-fail": "overlappingControls",
  "contrast-pass": null,
  "contrast-fail": "lowContrast",
};
const viewports = [
  { name: "desktop", width: 1440, height: 1000 },
  { name: "mobile", width: 390, height: 844 },
];
const unclearLabels = ["mehr", "filter", "ok", "weiter", "⋯", "＋", "+"];
const { values } = parseArgs({
  options: { out: { type: "string" }, chrome: { type: "string" } },
  strict: true,
});

if (!values.out || !isAbsolute(values.out)) {
  throw new Error("Use --out with an absolute output directory outside the repository.");
}
const output = resolve(values.out);
const relativeOutput = relative(repository, output);
if (relativeOutput === "" || (!relativeOutput.startsWith(`..${sep}`) && relativeOutput !== ".." && !isAbsolute(relativeOutput))) {
  throw new Error("Screenshot output must stay outside the repository.");
}

const chrome = values.chrome ?? process.env.CHROME_BIN ?? findChrome();
const profile = mkdtempSync(join(tmpdir(), "yomi-agent-visual-"));
mkdirSync(output, { recursive: true });
const port = await freePort();
const browser = spawn(chrome, [
  "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
  "--no-first-run", "--no-default-browser-check", "--remote-allow-origins=*",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "about:blank",
], { stdio: ["ignore", "ignore", "pipe"] });
let stderr = "";
browser.stderr.setEncoding("utf8");
browser.stderr.on("data", (part) => { stderr = (stderr + part).slice(-2000); });

class Cdp {
  #socket;
  #nextId = 0;
  #pending = new Map();

  constructor(url) {
    this.url = url;
  }

  async open() {
    this.#socket = new WebSocket(this.url);
    await new Promise((resolveOpen, rejectOpen) => {
      this.#socket.addEventListener("open", resolveOpen, { once: true });
      this.#socket.addEventListener("error", rejectOpen, { once: true });
      this.#socket.addEventListener("message", (event) => this.#receive(event.data));
      this.#socket.addEventListener("close", () => {
        for (const { reject } of this.#pending.values()) reject(new Error("DevTools connection closed."));
        this.#pending.clear();
      });
    });
  }

  command(method, params = {}) {
    const id = ++this.#nextId;
    return new Promise((resolveCommand, rejectCommand) => {
      this.#pending.set(id, { resolve: resolveCommand, reject: rejectCommand });
      this.#socket.send(JSON.stringify({ id, method, params }));
      setTimeout(() => {
        if (this.#pending.delete(id)) rejectCommand(new Error(`DevTools command timed out: ${method}`));
      }, 10_000).unref();
    });
  }

  close() {
    this.#socket?.close();
  }

  #receive(data) {
    const message = JSON.parse(data);
    const pending = this.#pending.get(message.id);
    if (!pending) return;
    this.#pending.delete(message.id);
    if (message.error) pending.reject(new Error(message.error.message));
    else pending.resolve(message.result ?? {});
  }
}

try {
  const version = await pollJson(`http://127.0.0.1:${port}/json/version`);
  const page = await createPage(port, "about:blank");
  const connection = new Cdp(page.webSocketDebuggerUrl);
  await connection.open();
  await connection.command("Page.enable");
  await connection.command("Runtime.enable");
  const report = {
    fixture: "de-task-board",
    source: fixture,
    browser: version.Browser,
    generatedAt: new Date().toISOString(),
    screenshots: [],
    measurements: [],
  };

  for (const viewport of viewports) {
    await connection.command("Emulation.setDeviceMetricsOverride", {
      width: viewport.width,
      height: viewport.height,
      deviceScaleFactor: 1,
      mobile: viewport.name === "mobile",
    });
    for (const quality of ["good", "poor"]) {
      await connection.command("Page.navigate", {
        url: `${pathToFileURL(fixture).href}?quality=${quality}`,
      });
      await waitForReady(connection);
      const measurement = await measure(connection, viewport, quality);
      const imagePath = join(output, `de-task-board-${quality}-${viewport.name}.png`);
      const screenshot = await connection.command("Page.captureScreenshot", {
        format: "png", fromSurface: true, captureBeyondViewport: false,
      });
      writeFileSync(imagePath, Buffer.from(screenshot.data, "base64"));
      report.measurements.push(measurement);
      report.screenshots.push(imagePath);
    }
  }

  await connection.command("Page.navigate", { url: `${pathToFileURL(fixture).href}?quality=good` });
  await waitForReady(connection);
  const interaction = await connection.command("Runtime.evaluate", {
    expression: `(() => {
      const checkbox = document.querySelector('.task-check');
      checkbox.click();
      return document.querySelector('[role=status]').textContent;
    })()`,
    returnByValue: true,
  });
  report.interaction = interaction.result.value;
  report.assertionCases = {};
  for (const name of Object.keys(assertionCases)) {
    await connection.command("Page.navigate", { url: `${pathToFileURL(assertionFixture).href}?case=${name}` });
    await waitForReady(connection);
    report.assertionCases[name] = await assertPage(connection);
  }
  report.checks = evaluate(report);
  report.passed = report.checks.every((entry) => entry.ok);
  writeFileSync(join(output, "report.json"), `${JSON.stringify(report, null, 2)}\n`);
  console.log(JSON.stringify({ output, passed: report.passed, checks: report.checks, screenshots: report.screenshots }, null, 2));
  if (!report.passed) process.exitCode = 1;
  connection.close();
} catch (error) {
  console.error(`${error.message}${stderr ? `\n${stderr}` : ""}`);
  process.exitCode = 1;
} finally {
  browser.kill("SIGTERM");
  await new Promise((resolveExit) => {
    if (browser.exitCode !== null) return resolveExit();
    browser.once("exit", resolveExit);
    setTimeout(() => browser.kill("SIGKILL"), 3000).unref();
  });
  rmSync(profile, { recursive: true, force: true });
}

function findChrome() {
  for (const name of ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable"]) {
    const result = spawnSync("sh", ["-lc", `command -v ${name}`], { encoding: "utf8" });
    if (result.status === 0 && result.stdout.trim()) return result.stdout.trim();
  }
  throw new Error("Could not find Chromium. Set CHROME_BIN or pass --chrome.");
}

async function freePort() {
  const server = createServer();
  await new Promise((resolveListen, rejectListen) => {
    server.once("error", rejectListen);
    server.listen(0, "127.0.0.1", resolveListen);
  });
  const available = server.address().port;
  await new Promise((resolveClose, rejectClose) => server.close((error) => error ? rejectClose(error) : resolveClose()));
  return available;
}

async function pollJson(url) {
  const deadline = Date.now() + 10_000;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok) return await response.json();
      lastError = new Error(`DevTools returned HTTP ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await delay(100);
  }
  throw new Error(`Chromium did not start DevTools: ${lastError?.message ?? "timeout"}`);
}

async function createPage(port, url) {
  const response = await fetch(`http://127.0.0.1:${port}/json/new?${encodeURIComponent(url)}`, { method: "PUT" });
  if (!response.ok) throw new Error(`Could not create browser page: HTTP ${response.status}`);
  return response.json();
}

async function waitForReady(connection) {
  const deadline = Date.now() + 5_000;
  while (Date.now() < deadline) {
    const result = await connection.command("Runtime.evaluate", {
      expression: "document.readyState", returnByValue: true,
    });
    if (result.result.value === "complete") {
      await delay(120);
      return;
    }
    await delay(40);
  }
  throw new Error("Fixture did not finish loading.");
}

async function assertPage(connection) {
  const result = await connection.command("Runtime.evaluate", { expression: `(${pageAssertions})()`, returnByValue: true });
  if (result.exceptionDetails) throw new Error(`Page assertions failed to run: ${result.exceptionDetails.text}`);
  return result.result.value;
}

async function measure(connection, viewport, quality) {
  const expression = `JSON.stringify((() => {
    const visible = (element) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
    };
    const controls = [...document.querySelectorAll('button, input, select, textarea, a[href]')].filter(visible);
    const labels = controls.map((element) => {
      const text = (element.innerText || element.value || '').trim();
      const iconOnly = ['⋯', '＋', '+'].includes(text);
      const associated = element.labels ? [...element.labels].map((label) => label.innerText).join(' ') : '';
      return (element.getAttribute('aria-label') || element.title || associated || (iconOnly ? '' : text)).trim();
    });
    const tabs = [...document.querySelectorAll('[role=tab]')];
    const root = document.documentElement;
    const sizes = controls.map((element) => {
      const target = element.closest('.check-target') || element;
      const rect = target.getBoundingClientRect();
      return { width: Math.round(rect.width), height: Math.round(rect.height) };
    });
    return {
      viewport: { width: innerWidth, height: innerHeight },
      document: { clientWidth: root.clientWidth, scrollWidth: root.scrollWidth, clientHeight: root.clientHeight, scrollHeight: root.scrollHeight },
      horizontalOverflow: root.scrollWidth > root.clientWidth,
      visibleControls: controls.length,
      unnamedControls: labels.filter((label) => !label).length,
      vagueControlLabels: labels.filter((label) => ${JSON.stringify(unclearLabels)}.includes(label.toLocaleLowerCase('de-DE'))),
      smallInteractiveTargets: sizes.filter((size) => size.width < 40 || size.height < 40).length,
      clippedTabs: tabs.filter((tab) => {
        const bounds = tab.getBoundingClientRect();
        const strip = tab.parentElement.getBoundingClientRect();
        return bounds.left < Math.max(strip.left, 0) - 1 ||
          bounds.right > Math.min(strip.right, innerWidth) + 1 ||
          tab.scrollWidth > tab.clientWidth + 1;
      }).length,
      selectedTabs: tabs.filter((tab) => tab.getAttribute('aria-selected') === 'true').length,
      taskCount: document.querySelectorAll('.task-row').length,
      decorativeChipCount: document.querySelectorAll('.chip').length,
      title: document.querySelector('h1')?.innerText ?? null,
      targetSizes: sizes
    };
  })())`;
  const result = await connection.command("Runtime.evaluate", { expression, returnByValue: true });
  if (result.exceptionDetails) throw new Error(`Could not measure fixture: ${result.exceptionDetails.text}`);
  return { quality, viewportName: viewport.name, ...JSON.parse(result.result.value), ...await assertPage(connection) };
}

function evaluate(report) {
  const find = (quality, viewportName) => report.measurements.find((entry) => entry.quality === quality && entry.viewportName === viewportName);
  const goodDesktop = find("good", "desktop");
  const goodMobile = find("good", "mobile");
  const poorDesktop = find("poor", "desktop");
  const poorMobile = find("poor", "mobile");
  return [
    check("captures four real screenshots", report.screenshots.length === 4),
    check("good desktop has no horizontal overflow", !goodDesktop.horizontalOverflow),
    check("good mobile has no horizontal overflow", !goodMobile.horizontalOverflow),
    check("good fixture names every visible control", goodDesktop.unnamedControls === 0 && goodMobile.unnamedControls === 0),
    check("good fixture uses usable visible target sizes", goodDesktop.smallInteractiveTargets === 0 && goodMobile.smallInteractiveTargets === 0),
    check("all good tab labels fit their strip", goodDesktop.clippedTabs === 0 && goodMobile.clippedTabs === 0),
    check("good task tabs expose one selected state", goodDesktop.selectedTabs === 1 && goodMobile.selectedTabs === 1),
    check("good German controls use specific labels", goodDesktop.vagueControlLabels.length === 0 && goodMobile.vagueControlLabels.length === 0),
    check("good completion control updates live status", report.interaction === "Erledigt: Startseite auf dem Handy prüfen"),
    check("poor fixture demonstrates desktop overflow", poorDesktop.horizontalOverflow),
    check("poor fixture demonstrates mobile overflow", poorMobile.horizontalOverflow),
    check("poor fixture demonstrates unnamed controls", poorMobile.unnamedControls > 0),
    check("poor fixture demonstrates undersized controls", poorMobile.smallInteractiveTargets > 0),
    check("poor fixture demonstrates unclear copy", poorMobile.vagueControlLabels.length > 0),
    check("poor fixture omits a selected tab state", poorDesktop.selectedTabs === 0 && poorMobile.selectedTabs === 0),
    check("poor fixture adds decorative chips", poorMobile.decorativeChipCount > 0),
    ...["clippedText", "overlappingControls", "lowContrast"].map((key) =>
      check(`good fixture has no ${key}`, goodDesktop[key].length === 0 && goodMobile[key].length === 0)),
    ...Object.entries(assertionCases).map(([name, expected]) => {
      const found = report.assertionCases[name];
      const tripped = ["clippedText", "overlappingControls", "lowContrast"].filter((key) => found[key].length);
      return check(`assertion case ${name}`, tripped.join() === (expected ?? ""));
    }),
  ];
}

function check(name, ok) {
  return { name, ok: Boolean(ok) };
}

function delay(milliseconds) {
  return new Promise((resolveDelay) => setTimeout(resolveDelay, milliseconds));
}
