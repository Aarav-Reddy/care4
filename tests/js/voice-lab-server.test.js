"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const {Readable} = require("node:stream");
const {EventEmitter} = require("node:events");
const {existsSync, readFileSync} = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const host = "127.0.0.1:8181";
const origin = "http://" + host;
const browserKey = "a".repeat(43);
const textType = "text/plain;charset=UTF-8";
const source = readFileSync(path.join(__dirname, "../../scripts/voice_lab_ui/voice.js"), "utf8");
const workletSource = readFileSync(path.join(__dirname, "../../static/js/candidate-pcm-worklet.js"), "utf8");
const page = readFileSync(path.join(__dirname, "../../scripts/voice_lab_ui/index.html"), "utf8");
const consentVersion = page.match(/<fieldset id="choices" data-notice="([^"]+)"/)[1];

async function harness(overrides = {}) {
  const {createVoiceLab, LEASE_MS, SESSION_MS, MAX_PCM_BYTES} = await import("../../scripts/voice_lab_server.mjs");
  let now = 1000, stopped = 0;
  const calls = [];
  const lab = createVoiceLab({host, prompts: {more: "I need more time."}, phrases: {wait: "Please wait a moment."},
    assets: new Map([["/", "<main>practice</main>"], ["/voice.js", source], ["/microphone.js", workletSource]]),
    clock: () => now, makeWorker: () => ({
      async run(message) {
        calls.push({op: message.op, flags: message.purposes, id: message.promptId || message.phraseId});
        return message.op === "fit" ? {analysis: {status: "uncertain", reason: "Example only."}, hasProfile: true}
          : {samples: new Float32Array([0.25, -0.25])};
      },
      stop() { stopped++; },
    }), ...overrides});
  let key = browserKey;
  async function request(route, {method = "POST", headers = {}, body = "", token = key,
                                  peer = "127.0.0.1", raw = null} = {}) {
    const bytes = Buffer.isBuffer(body) ? body : Buffer.from(body);
    const req = raw || Readable.from(bytes.length ? [Buffer.from(bytes)] : []);
    Object.assign(req, {url: route, method, socket: {remoteAddress: peer},
      headers: {host, origin, "sec-fetch-site": "same-origin", "sec-fetch-mode": "same-origin",
        "sec-fetch-dest": "empty", "content-length": String(bytes.length), "content-type": textType,
        authorization: "Bearer " + token, ...headers}});
    const res = new EventEmitter();
    res.writeHead = (status, h) => { res.status = status; res.headers = h; };
    res.end = (data, done) => {
      res.body = Buffer.from(data);
      res.writableEnded = true;
      done?.();
      res.emit("close");
    };
    await lab.handle(req, res);
    return res;
  }
  async function claim() {
    const paired = await request("/api/pair");
    assert.equal(paired.status, 200);
    assert.equal(lab.approve(JSON.parse(paired.body).code), true);
    const res = await request("/api/claim");
    assert.equal(res.status, 200);
    key = JSON.parse(res.body).key;
    return key;
  }
  const consent = (purposes = "both") => request("/api/consent", {body: consentVersion + ":adult-self:" + purposes});
  const fit = (buffer = Buffer.alloc(16000)) => request("/api/fit", {body: buffer, headers: {"content-type": "application/octet-stream"}});
  return {lab, request, claim, consent, fit, calls, stopped: () => stopped, tick(ms) { now += ms; lab.sweep(); },
    LEASE_MS, SESSION_MS, MAX_PCM_BYTES};
}

test("requires the exact peer, host, origin, fetch metadata and paired browser key", async () => {
  const h = await harness();
  const rejected = [{peer: "::1"}, {peer: "192.0.2.10"}, {headers: {host: "bad.example"}},
    {headers: {origin: undefined}}, {headers: {origin: "null"}}, {headers: {origin: "https://bad.example"}},
    {headers: {"sec-fetch-site": "cross-site"}}, {headers: {"sec-fetch-site": undefined}},
    {headers: {"sec-fetch-mode": "navigate"}}, {headers: {"sec-fetch-dest": "document"}}, {token: "invalid"}];
  for (const opt of rejected) assert.equal((await h.request("/api/pair", opt)).status, 403);
  const key = await h.claim();
  assert.notEqual(key, browserKey);
  assert.equal((await h.request("/api/claim", {token: browserKey})).status, 403);
  assert.equal((await h.request("/api/withdraw", {token: browserKey})).status, 403);
  assert.equal((await h.request("/api/heartbeat", {token: key})).status, 204);
  assert.equal((await h.request("/api/withdraw")).status, 204);
  assert.equal((await h.request("/api/heartbeat")).status, 403);
  assert.equal((await h.request("/api/claim", {token: browserKey})).status, 403);
});

test("serves only fixed assets and blocks cross-site pages, frames, and arbitrary paths", async () => {
  const h = await harness();
  const pageHeaders = {"sec-fetch-site": "none", "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"};
  const ok = await h.request("/", {method: "GET", headers: pageHeaders});
  assert.equal(ok.status, 200);
  assert.equal(ok.headers["Cache-Control"], "no-store");
  assert.match(ok.headers["Content-Security-Policy"], /frame-ancestors 'none'/);
  assert.equal((await h.request("/", {method: "GET", headers: {...pageHeaders, "sec-fetch-site": "cross-site"}})).status, 403);
  assert.equal((await h.request("/", {method: "GET", headers: {...pageHeaders, "sec-fetch-dest": "iframe"}})).status, 403);
  assert.equal((await h.request("/../voice_lab_model.mjs", {method: "GET", headers: pageHeaders})).status, 404);
  const worklet = await h.request("/microphone.js", {method: "GET", headers: {"sec-fetch-mode": "cors", "sec-fetch-dest": "audioworklet"}});
  assert.equal(worklet.status, 200);
  assert.equal(worklet.headers["Content-Type"], "text/javascript; charset=utf-8");
  assert.equal(worklet.body.toString(), workletSource);
});

test("checks the consent notice, adulthood, own voice and selected purposes before model use", async () => {
  const h = await harness();
  await h.claim();
  assert.equal((await h.fit()).status, 409);
  for (const body of ["", "analysis", "v0:adult-self:both", "v1:self:both", "v1:adult:both", "v1:adult-self:none"]) {
    assert.equal((await h.request("/api/consent", {body})).status, 400);
  }
  assert.equal((await h.request("/api/consent", {body: "x".repeat(33)})).status, 413);
  assert.equal((await h.consent("analysis")).status, 200);
  assert.equal((await h.consent("both")).status, 409);
  const data = JSON.parse((await h.fit()).body);
  assert.deepEqual(data.phrases, {});
  assert.equal(data.analysis.status, "uncertain");
  assert.deepEqual(h.calls[0], {op: "fit", flags: {analysis: true, synthesis: false}, id: "more"});
  assert.equal((await h.request("/api/play", {body: "wait"})).status, 409);
  assert.equal((await h.fit()).status, 409);
  await h.request("/api/withdraw");
  assert.equal(h.stopped(), 1);
});

test("permits synthetic playback alone, accepts only fixed phrases, and suppresses unrequested analysis", async () => {
  const h = await harness();
  await h.claim();
  await h.consent("synthesis");
  const result = JSON.parse((await h.fit()).body);
  assert.equal(result.analysis, null);
  assert.deepEqual(result.phrases, {wait: "Please wait a moment."});
  assert.deepEqual(h.calls[0].flags, {analysis: false, synthesis: true});
  for (const body of ["", "toString", "an unlisted line"]) assert.equal((await h.request("/api/play", {body})).status, 400);
  const out = await h.request("/api/play", {body: "wait"});
  assert.equal(out.status, 200);
  assert.equal(out.headers["Content-Type"], "application/octet-stream");
  assert.equal(out.body.readFloatLE(0), 0.25);
});

test("rejects malformed, oversized and nonfinite PCM before starting a worker", async () => {
  for (const [kind, code] of [["too small", 400], ["too large", 413], ["unaligned", 400], ["infinite", 400], ["NaN", 400], ["range", 400], ["type", 415]]) {
    const h = await harness();
    await h.claim();
    await h.consent();
    let data = Buffer.alloc(8000);
    if (kind === "too small") data = Buffer.alloc(4);
    if (kind === "too large") data = Buffer.alloc(h.MAX_PCM_BYTES + 4);
    if (kind === "unaligned") data = Buffer.alloc(8001);
    if (kind === "infinite") data.writeFloatLE(Infinity);
    if (kind === "NaN") data.writeFloatLE(NaN);
    if (kind === "range") data.writeFloatLE(-2);
    const result = kind === "type" ? await h.request("/api/fit", {body: data}) : await h.fit(data);
    assert.equal(result.status, code, kind);
    assert.equal(h.calls.length, 0);
    assert.equal((await h.request("/api/heartbeat")).status, 403);
  }
});

test("expires unused links, abandoned tabs, and active sessions even with heartbeats", async () => {
  const unused = await harness();
  unused.tick(unused.SESSION_MS);
  assert.equal((await unused.request("/api/pair")).status, 403);
  const stale = await harness();
  await stale.claim();
  await stale.consent();
  await stale.fit();
  stale.tick(stale.LEASE_MS);
  assert.equal(stale.stopped(), 1);
  assert.equal((await stale.request("/api/play", {body: "wait"})).status, 403);
  const active = await harness();
  await active.claim();
  for (let elapsed = 5000; elapsed < active.SESSION_MS; elapsed += 5000) {
    active.tick(5000);
    assert.equal((await active.request("/api/heartbeat")).status, 204);
  }
  active.tick(5000);
  assert.equal((await active.request("/api/heartbeat")).status, 403);
});

test("withdrawal and model timeout stop an outstanding fit and prevent late results", async () => {
  for (const action of ["withdraw", "timeout"]) {
    let start, complete, stopCount = 0;
    const running = new Promise(resolve => { start = resolve; });
    const h = await harness({modelTimeout: action === "timeout" ? 10 : 5000, makeWorker: () => ({
      run() { return new Promise(resolve => { complete = resolve; start(); }); },
      stop() { stopCount++; complete({analysis: {status: "match"}, hasProfile: true}); },
    })});
    await h.claim();
    await h.consent();
    const pending = h.fit();
    await running;
    assert.equal((await h.fit()).status, 409);
    if (action === "withdraw") await h.request("/api/withdraw");
    assert.equal((await pending).status, 410);
    assert.equal(stopCount, 1);
    assert.equal((await h.request("/api/play", {body: "wait"})).status, 403);
  }
});

test("a withdrawal during upload prevents the buffered take from entering a worker", async () => {
  const h = await harness();
  await h.claim();
  await h.consent();
  const stream = new Readable({read() {}});
  const pending = h.request("/api/fit", {raw: stream, body: Buffer.alloc(8000), headers: {"content-type": "application/octet-stream"}});
  stream.push(Buffer.alloc(4000));
  await h.request("/api/withdraw");
  stream.push(Buffer.alloc(4000));
  stream.push(null);
  assert.equal((await pending).status, 410);
  assert.equal(h.calls.length, 0);
});

test("the capture processor enforces four seconds even when the page timer stalls", () => {
  let Processor;
  class Base { constructor() { this.port = {postMessage: data => { this.result = data; }}; } }
  for (const rate of [16000, 44100, 48000]) {
    vm.runInNewContext(workletSource, {AudioWorkletProcessor: Base,
      registerProcessor: (_name, P) => { Processor = P; }, Float32Array, sampleRate: rate});
    const take = new Processor({processorOptions: {maxSeconds: 4}});
    const frame = new Float32Array(128).fill(0.25);
    for (let i = 0; i < Math.ceil(4 * rate / frame.length) + 2; i++) take.process([[frame]]);
    assert.equal(take.samples, null);
    assert.equal(take.result.length, 64000);
    assert.ok(take.result.every(s => Math.abs(s - 0.25) < 1e-6));
    const early = new Processor({processorOptions: {maxSeconds: 4}});
    early.process([[new Float32Array(rate / 10)]]);
    early.port.onmessage({data: "finish"});
    assert.equal(early.result.length, 1600);
  }
});

function browserHarness(opts = {}) {
  class Element extends EventEmitter {
    constructor() { super(); this.checked = false; this.disabled = false; this.hidden = false; this.dataset = {}; this.children = []; }
    addEventListener(...args) { this.on(...args); }
    focus() {}
    replaceChildren() { this.children.length = 0; }
    append(child) { this.children.push(child); }
  }
  const document = new Element(), window = new Element(), nodes = new Map();
  const el = id => { if (!nodes.has(id)) nodes.set(id, new Element()); return nodes.get(id); };
  el("choices").dataset.notice = consentVersion;
  document.getElementById = el;
  document.createElement = () => new Element();
  const requests = [];
  let approved = !opts.waitForPair;
  let micRequests = 0, micStops = 0, contextCloses = 0, worklet;
  const track = new Element();
  track.stop = () => { micStops++; };
  const live = {getTracks: () => [track], getAudioTracks: () => [track]};
  class AudioContext {
    constructor() {
      this.sampleRate = 48000;
      this.audioWorklet = {addModule: async url => { assert.equal(url, "/microphone.js"); }};
    }
    async resume() {}
    async close() { contextCloses++; }
    createMediaStreamSource() { return {connect() {}, disconnect() {}}; }
  }
  class AudioWorkletNode {
    constructor(ctx, name, options) {
      assert.equal(ctx.sampleRate, 48000);
      assert.equal(name, "care4-candidate-microphone");
      assert.equal(options.processorOptions.maxSeconds, 4);
      this.port = {close() {}, postMessage() {}};
      worklet = this;
    }
    connect() {}
    disconnect() {}
  }
  const mediaDevices = {getUserMedia: () => { micRequests++; return opts.permission || Promise.resolve(live); }};
  const timers = new Map();
  function timer(fn, ms) { const id = Symbol(); timers.set(id, {fn, ms}); return id; }
  const fetch = async (route, init) => {
    requests.push({route, token: init.headers.Authorization, body: init.body});
    if (route === "/api/claim" && !approved) return {status: 202, ok: true};
    const values = {"/api/pair": {code: "304751", waitMs: 60000}, "/api/claim": {key: "claimed", lifetime: 300000}, "/api/consent": {prompt: "I need more time."}};
    if (route === "/api/fit" && opts.fit) await opts.fit;
    return {ok: true, json: async () => values[route] || {analysis: {status: "uncertain", reason: "Synthetic input."},
      phrases: {wait: "Please wait a moment."}}};
  };
  vm.runInNewContext(source, {document, window, crypto: require("node:crypto").webcrypto, btoa,
    navigator: {mediaDevices}, setInterval: timer, clearInterval: id => timers.delete(id), setTimeout: timer,
    clearTimeout: id => timers.delete(id), AbortController, AudioContext, AudioWorkletNode, Float32Array, fetch});
  return {el, window, document, requests, live, timers, approvePair: () => { approved = true; }, micRequests: () => micRequests, micStops: () => micStops,
    contextCloses: () => contextCloses, worklet: () => worklet, tick: () => new Promise(resolve => setImmediate(resolve))};
}

test("the page requires each attestation and a purpose before requesting live audio", async () => {
  const h = browserHarness();
  await h.tick();
  assert.equal(h.requests[0].route, "/api/pair");
  assert.match(h.requests[0].token, /^Bearer [A-Za-z0-9_-]{43}$/);
  assert.equal(h.el("consent").disabled, true);
  for (const id of ["adult", "self", "analysis"]) {
    h.el(id).checked = true;
    h.el(id).emit("change");
  }
  h.el("consent").emit("click");
  h.el("record").emit("click");
  await h.tick();
  assert.equal(h.micRequests(), 0);
  assert.equal(h.requests.length, 2);
  h.el("grant").checked = true;
  h.el("grant").emit("change");
  assert.equal(h.el("consent").disabled, false);
  h.el("consent").emit("click");
  await h.tick();
  assert.equal(h.requests[2].body, consentVersion + ":adult-self:analysis");
  assert.equal(h.el("prompt").textContent, "I need more time.");
  assert.equal(h.micRequests(), 0);
  h.el("record").emit("click");
  await h.tick();
  assert.equal(h.micRequests(), 1);
  assert.equal(h.el("status").dataset.recording, "true");
  h.el("stop").emit("click");
  assert.equal(h.micStops(), 1);
  assert.equal(h.el("status").dataset.recording, "false");
  h.el("withdraw").emit("click");
  assert.equal(h.timers.size, 0);
});

test("hiding a tab releases late microphone grants and cannot reopen recording", async () => {
  let permit;
  const h = browserHarness({permission: new Promise(resolve => { permit = resolve; })});
  await h.tick();
  for (const id of ["adult", "self", "grant", "synthesis"]) h.el(id).checked = true;
  h.el("consent").emit("click");
  await h.tick();
  h.el("record").emit("click");
  await h.tick();
  h.document.hidden = true;
  h.document.emit("visibilitychange");
  permit(h.live);
  await h.tick();
  assert.equal(h.micStops(), 1);
  assert.equal(h.contextCloses(), 1);
  assert.equal(h.worklet(), undefined);
  assert.equal(h.el("record").disabled, true);
  assert.equal(h.el("mic").hidden, true);
  assert.equal(h.requests.at(-1).route, "/api/withdraw");
  assert.equal(h.el("synthesis").checked, false);
  assert.equal(h.timers.size, 0);
});

test("page exit during analysis drops late output, clears samples, and removes all playback controls", async () => {
  let complete;
  const h = browserHarness({fit: new Promise(resolve => { complete = resolve; })});
  await h.tick();
  for (const id of ["adult", "self", "grant", "analysis", "synthesis"]) h.el(id).checked = true;
  h.el("consent").emit("click");
  await h.tick();
  h.el("record").emit("click");
  await h.tick();
  const clip = new Float32Array(6400).fill(0.2);
  h.worklet().port.onmessage({data: clip});
  await h.tick();
  h.window.emit("pagehide");
  complete();
  await h.tick();
  assert.equal(h.el("result").textContent, "");
  assert.equal(h.el("playback").hidden, true);
  assert.equal(h.el("phrases").children.length, 0);
  assert.equal(h.requests.at(-1).route, "/api/withdraw");
  assert.ok(clip.every(value => value === 0));
  assert.equal(h.timers.size, 0);
});

test("opening text practice declines voice and ends the session", async () => {
  const h = browserHarness();
  await h.tick();
  h.el("textPractice").open = true;
  h.el("textPractice").emit("toggle");
  await h.tick();
  assert.equal(h.micRequests(), 0);
  assert.equal(h.requests.at(-1).route, "/api/withdraw");
  assert.equal(h.el("choices").disabled, true);
});

test("only the browser with the pending key can claim after terminal approval", async () => {
  const h = await harness();
  const other = "b".repeat(43);
  const pair = await h.request("/api/pair");
  const {code} = JSON.parse(pair.body);
  assert.match(code, /^\d{6}$/);
  assert.equal((await h.request("/api/claim")).status, 202);
  assert.equal((await h.request("/api/claim")).status, 429);
  assert.equal((await h.request("/api/pair", {token: other})).status, 409);
  assert.equal((await h.request("/api/claim", {token: other})).status, 403);
  assert.equal((await h.request("/api/withdraw", {token: other})).status, 403);
  assert.equal(h.lab.approve("wrong"), false);
  assert.equal(h.lab.approve(code), true);
  assert.equal(h.lab.approve(code), false);
  assert.equal((await h.request("/api/claim", {token: other})).status, 403);
  const claim = await h.request("/api/claim");
  assert.equal(claim.status, 200);
  assert.notEqual(JSON.parse(claim.body).key, browserKey);
  assert.equal((await h.request("/api/withdraw", {token: browserKey})).status, 403);
});

test("expired, withdrawn, and repeatedly mistyped pairing codes require a fresh launch", async () => {
  for (const cause of ["timeout", "withdrawal", "mistyped"]) {
    const h = await harness();
    const {code} = JSON.parse((await h.request("/api/pair")).body);
    if (cause === "timeout") h.tick(60000);
    if (cause === "withdrawal") assert.equal((await h.request("/api/withdraw")).status, 204);
    if (cause === "mistyped") for (let i = 0; i < 3; i++) assert.equal(h.lab.approve("invalid"), false);
    assert.equal(h.lab.approve(code), false);
    assert.equal((await h.request("/api/claim")).status, 403);
    assert.equal((await h.request("/api/pair", {token: "b".repeat(43)})).status, 403);
  }
});

test("launching without a controlling terminal exits before exposing an HTTP service", () => {
  const result = require("node:child_process").spawnSync(process.execPath,
    [path.join(__dirname, "../../scripts/voice_lab_server.mjs")], {encoding: "utf8", timeout: 3000});
  assert.equal(result.status, 1);
  assert.equal(result.stdout, "");
  assert.match(result.stderr, /interactive terminal/);
});

test("the pending tab can switch to the terminal and return to finish pairing", async () => {
  const h = browserHarness({waitForPair: true});
  await h.tick();
  assert.equal(h.el("pairCode").textContent, "304751");
  h.document.hidden = true;
  h.document.emit("visibilitychange");
  h.approvePair();
  await h.tick();
  assert.equal(h.el("pairing").hidden, false);
  assert.equal(h.micRequests(), 0);
  assert.ok(h.requests.every(r => r.route !== "/api/withdraw"));
  h.document.hidden = false;
  h.document.emit("visibilitychange");
  await h.tick();
  assert.equal(h.el("pairing").hidden, true);
  assert.equal(h.el("pairCode").textContent, "");
  assert.equal(h.el("choices").disabled, false);
  h.window.emit("pagehide");
  assert.equal(h.requests.at(-1).route, "/api/withdraw");
});

test("the HTTP endpoint refuses even one sample past the four-second consent limit", async () => {
  const h = await harness();
  await h.claim();
  await h.consent();
  assert.equal((await h.fit(Buffer.alloc((4 * 16000 + 1) * 4))).status, 413);
  assert.equal(h.calls.length, 0);
});

const modelAssets = path.resolve(__dirname, "../../.care4/voice-models");
const installed = ["kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx", "wav2vec2-base-960h/model_q4.onnx"]
  .every(name => existsSync(path.join(modelAssets, name)));

test("a paired session fits public synthetic speech and plays a new phrase through the real worker", {
  skip: installed ? false : "Optional local Kitten and Wav2Vec2 models are unavailable",
  timeout: 90000,
}, async () => {
  const {createVoiceLabModel, PROMPTS, PHRASES} = await import("../../scripts/voice_lab_model.mjs");
  const h = await harness({makeWorker: undefined, prompts: {more: PROMPTS.more}, phrases: PHRASES});
  let pcm;
  try {
    await h.claim();
    assert.equal(JSON.parse((await h.consent()).body).prompt, PROMPTS.more);
    const generator = await createVoiceLabModel();
    try {
      const reading = await generator.renderPublic("more", {mix: 1});
      let Processor;
      class Base { constructor() { this.port = {postMessage: result => { pcm = result; }}; } }
      vm.runInNewContext(workletSource, {AudioWorkletProcessor: Base, Float32Array, sampleRate: reading.sampleRate,
        registerProcessor: (_name, P) => { Processor = P; }});
      const capture = new Processor({processorOptions: {maxSeconds: 4}});
      capture.process([[reading.samples]]);
      capture.port.onmessage({data: "finish"});
      reading.samples.fill(0);
    } finally { await generator.close(); }
    const fit = await h.fit(Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength));
    assert.equal(fit.status, 200);
    const result = JSON.parse(fit.body);
    assert.equal(result.analysis.status, "match");
    assert.equal(result.analysis.match, "plain");
    assert.equal(result.phrases.wait, PHRASES.wait);
    const reply = await h.request("/api/play", {body: "wait"});
    assert.equal(reply.status, 200);
    assert.equal(reply.headers["Content-Type"], "application/octet-stream");
    assert.ok(reply.body.length > 2400 * 4);
    const audio = new Float32Array(reply.body.buffer, reply.body.byteOffset, reply.body.length / 4);
    assert.ok(audio.every(value => Number.isFinite(value) && Math.abs(value) <= 1));
    assert.ok(audio.some(value => Math.abs(value) > 0.05));
    audio.fill(0);
    assert.equal((await h.request("/api/withdraw")).status, 204);
    assert.equal((await h.request("/api/play", {body: "wait"})).status, 403);
  } finally {
    pcm?.fill(0);
    h.lab.close();
  }
});
