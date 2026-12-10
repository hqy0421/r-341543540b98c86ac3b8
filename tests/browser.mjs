import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync, rmSync} from "node:fs";
import {join, resolve} from "node:path";
import {setTimeout as delay} from "node:timers/promises";

const root = process.cwd();
const chrome = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
].find(path => path && existsSync(path));
assert.ok(chrome, "Install Chrome/Edge or set CHROME_PATH");

mkdirSync(join(root, "build"), {recursive: true});
const temporary = mkdtempSync(join(root, "build", "probe-"));
const profile = join(temporary, "chromium");
const evidence = {engine: chrome, visits: [], reader: null, ui: null};
let browser;
let server;
let websocket;

async function waitFor(description, condition, timeout = 15000) {
  const end = Date.now() + timeout;
  let lastError;
  while (Date.now() < end) {
    try {
      const value = await condition();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await delay(80);
  }
  throw new Error(description + " timed out" + (lastError ? ": " + lastError.message : ""));
}

async function startServer() {
  server = spawn(process.env.PYTHON ?? "python",
    ["policypreview.py", "serve", "--port", "0", "--database", join(temporary, "shelf.sqlite")],
    {cwd: root, stdio: ["ignore", "pipe", "inherit"], windowsHide: true});
  let output = "";
  server.stdout.on("data", chunk => { output += chunk; });
  return waitFor("local server", () => output.match(/http:\/\/127\.0\.0\.1:\d+/)?.[0]);
}

async function browserPort() {
  browser = spawn(chrome, [
    "--headless=new", "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1",
    "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
    "--disable-component-update", "--disable-sync",
    "--user-data-dir=" + profile, "about:blank",
  ], {stdio: "ignore", windowsHide: true});
  const portFile = join(profile, "DevToolsActivePort");
  return waitFor("Chromium startup", () => {
    if (!existsSync(portFile)) return false;
    return Number(readFileSync(portFile, "utf8").split(/\r?\n/)[0]);
  }, 30000);
}

class Cdp {
  constructor(endpoint) {
    this.socket = new WebSocket(endpoint);
    this.sequence = 0;
    this.pending = new Map();
    this.events = [];
    this.socket.addEventListener("message", event => {
      const data = JSON.parse(event.data);
      if (data.id) {
        const pending = this.pending.get(data.id);
        if (!pending) return;
        this.pending.delete(data.id);
        if (data.error) pending.reject(new Error(data.error.message));
        else pending.resolve(data.result);
      } else {
        this.events.push(data);
      }
    });
  }

  ready() {
    return new Promise((resolve, reject) => {
      if (this.socket.readyState === WebSocket.OPEN) return resolve();
      this.socket.addEventListener("open", resolve, {once: true});
      this.socket.addEventListener("error", reject, {once: true});
    });
  }

  async call(method, params = {}, sessionId) {
    const id = ++this.sequence;
    return new Promise((resolve, reject) => {
      this.pending.set(id, {resolve, reject});
      this.socket.send(JSON.stringify({id, method, params, ...(sessionId ? {sessionId} : {})}));
    });
  }

  async page() {
    const {targetId} = await this.call("Target.createTarget", {url: "about:blank"});
    const {sessionId} = await this.call("Target.attachToTarget", {targetId, flatten: true});
    const page = new Page(this, sessionId);
    await page.call("Page.enable");
    await page.call("Runtime.enable");
    await page.call("Network.enable");
    return page;
  }
}

class Page {
  constructor(cdp, id) {
    this.cdp = cdp;
    this.id = id;
  }

  call(method, params = {}) {
    return this.cdp.call(method, params, this.id);
  }

  async evaluate(expression) {
    const result = await this.call("Runtime.evaluate", {
      expression, awaitPromise: true, returnByValue: true,
    });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result.value;
  }

  async navigate(url) {
    const nav = await this.call("Page.navigate", {url});
    assert.equal(nav.errorText, undefined);
    await waitFor("page navigation", async () => this.evaluate(
      "location.href === " + JSON.stringify(url) + " && document.readyState === 'complete'"));
  }

  state(value) {
    return waitFor("page state " + value, () => this.evaluate(
      "document.querySelector('#session-status')?.dataset.state===" + JSON.stringify(value)));
  }

  click(selector) {
    return this.evaluate("document.querySelector(" + JSON.stringify(selector) + ").click()");
  }

  responses() {
    return this.cdp.events.filter(event =>
      event.sessionId === this.id && event.method === "Network.responseReceived")
      .map(event => {
        const response = event.params.response;
        return {url: response.url, status: response.status, mime: response.mimeType,
                headers: response.headers};
      });
  }

  timing() {
    return this.evaluate("performance.getEntriesByType('resource').map(x=>({name:x.name,initiator:x.initiatorType,start:x.startTime,end:x.responseEnd,decoded:x.decodedBodySize}))");
  }
}

async function api(origin, route, payload) {
  const response = await fetch(origin + "/api/" + route, payload === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  });
  const value = await response.json();
  assert.ok(response.ok, JSON.stringify(value));
  return value;
}

function names(rows) {
  return rows.map(row => row.asset).sort();
}

async function visit(origin, cdp, policy, expectedGate) {
  const report = await api(origin, "review/exhibition/" + policy);
  const session = await api(origin, "record/exhibition/" + policy, {});
  const page = await cdp.page();
  const url = origin + session.url;
  await page.navigate(url);
  await page.state("opening");
  const opening = await page.timing();
  assert(!opening.some(row => row.name.endsWith("/notes.json")));
  assert(!opening.some(row => row.name.endsWith("/labels.json")));
  await page.click("#detail");
  await page.state("detail");
  const detail = await page.timing();
  const catalogTimings = detail.filter(row => row.name.startsWith(url + "assets/"));
  assert(catalogTimings.every(row => row.end >= row.start && row.decoded > 0));
  assert(!catalogTimings.some(row => row.name.includes("reserved") || row.name.includes("study.png")));
  await page.click("#finish");
  await page.state("filed");
  const finished = await api(origin, "session/" + session.id);
  assert.equal(finished.receipt.complete, true);
  assert.deepEqual(names(finished.receipt.samples), [...report.members].sort());
  const current = await api(origin, "review/exhibition/" + policy);
  assert.equal(current.gate.status, expectedGate);
  const responses = page.responses();
  const doc = responses.find(row => row.url === url);
  assert(doc);
  assert(Object.entries(doc.headers).some(([key, value]) =>
    key.toLowerCase() === "content-security-policy" && value.includes("default-src 'none'")));
  evidence.visits.push({
    url, profile: policy, session: session.id, gate: current.gate.status,
    opening, detail, receipt: finished.receipt,
    documentHeaders: doc.headers,
    deliveredResponses: responses.filter(row => row.url.startsWith(url + "assets/")),
  });
  return current;
}

async function exercise(origin, cdp) {
  const ui = await cdp.page();
  await ui.navigate(origin + "/");
  await waitFor("operator review", () => ui.evaluate(
    "document.querySelector('#panel')?.textContent.includes('Resource review')"));
  const initialStatus = await ui.evaluate("document.querySelector('#panel').textContent");
  assert(initialStatus.includes("Awaiting recording"));
  const title = await ui.evaluate("document.title");
  evidence.ui = {title, initialGate: "awaiting-recording"};
  const publicReview = await visit(origin, cdp, "public", "ready");
  await visit(origin, cdp, "gallery", "policy-hold");
  await ui.click("#refresh");
  await waitFor("operator publication", () => ui.evaluate(
    "Array.from(document.querySelectorAll('button')).some(x=>x.textContent==='Publish to reader'&&!x.disabled)"));
  await ui.evaluate("Array.from(document.querySelectorAll('button')).find(x=>x.textContent==='Publish to reader').click()");
  const history = await waitFor("publication", async () => {
    const row = await api(origin, "history/exhibition");
    return row.packages.length ? row : false;
  });
  const packet = history.packages.find(row => row.active);
  assert.equal(packet.profile, "public");
  await ui.evaluate("Array.from(document.querySelectorAll('#tabs button')).find(x=>x.textContent==='Shelf handover').click()");
  await waitFor("shelf handover", () => ui.evaluate(
    "document.querySelector('#panel')?.textContent.includes('Aligned with review')"));
  evidence.ui.handover = "aligned";
  const read = await cdp.page();
  const readerUrl = origin + "/sealed/" + packet.id + "/";
  const readerLocation = await fetch(origin + "/reader/exhibition/", {redirect: "manual"});
  assert.equal(readerLocation.status, 302);
  assert.equal(origin + readerLocation.headers.get("location"), readerUrl);
  await read.navigate(readerUrl);
  assert.equal(await read.evaluate("document.querySelector('h1').textContent"), "Spring exhibitions");
  assert.equal(await read.evaluate("document.documentElement.dataset.room"), "open");
  assert.equal(await read.evaluate("!!document.querySelector('#finish')"), false);
  const readerTiming = await read.timing();
  assert(readerTiming.some(row => row.name.endsWith("/cover.png")));
  assert(!readerTiming.some(row => row.name.includes("observer.js") || row.name.includes("reserved")));
  const readerDoc = read.responses().find(row => row.url === readerUrl);
  assert(readerDoc);
  evidence.reader = {url: readerUrl, packet: packet.id, selectedProof: publicReview.gate.receipt,
                     timings: readerTiming, headers: readerDoc.headers, title: "Spring exhibitions"};
  const archive = await fetch(origin + "/download/" + packet.id);
  assert.equal(archive.status, 200);
  assert.equal(archive.headers.get("content-type"), "application/zip");
  evidence.reader.archiveBytes = (await archive.arrayBuffer()).byteLength;
  evidence.ui.published = true;
}

try {
  const origin = await startServer();
  const port = await browserPort();
  const version = await waitFor("Chromium DevTools", async () => {
    const response = await fetch("http://127.0.0.1:" + port + "/json/version");
    return response.json();
  });
  evidence.browser = version.Browser;
  evidence.browserUserAgent = version["User-Agent"];
  const cdp = new Cdp(version.webSocketDebuggerUrl);
  websocket = cdp.socket;
  await cdp.ready();
  await exercise(origin, cdp);
  if (process.env.BROWSER_EVIDENCE) {
    writeFileSync(resolve(process.env.BROWSER_EVIDENCE), JSON.stringify(evidence, null, 2));
  }
  console.log(JSON.stringify({
    browser: evidence.browser,
    ui: evidence.ui,
    visits: evidence.visits.map(row => ({
      policy: row.profile, gate: row.gate, openingEntries: row.opening.length,
      selectedTimings: row.receipt.metrics.requests, observed: row.receipt.observed,
    })),
    reader: {resources: evidence.reader.timings.length, archiveBytes: evidence.reader.archiveBytes},
  }, null, 2));
  await cdp.call("Browser.close").catch(() => {});
} finally {
  websocket?.close();
  if (browser && browser.exitCode === null) browser.kill();
  if (server && server.exitCode === null) server.kill();
  await delay(600);
  try { rmSync(temporary, {recursive: true, force: true, maxRetries: 4, retryDelay: 200}); }
  catch (error) { console.error("Local probe directory left at", temporary, error.message); }
}
