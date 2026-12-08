// Single-user loopback host. Only the worker can hold a fitted voice profile.
import http from "node:http";
import {createInterface} from "node:readline";
import {randomBytes, randomInt, timingSafeEqual} from "node:crypto";
import {readFile, realpath} from "node:fs/promises";
import {fileURLToPath, pathToFileURL} from "node:url";
import {Worker, isMainThread, parentPort, workerData} from "node:worker_threads";

export const MAX_PCM_BYTES = 4 * 16000 * Float32Array.BYTES_PER_ELEMENT;
export const LEASE_MS = 18000;
export const SESSION_MS = 5 * 60 * 1000;
const MODEL_MS = 90000;
const secret = () => randomBytes(32).toString("base64url");
const failure = status => Object.assign(new Error("Local voice request failed."), {status});

function authorized(header, key) {
  if (!key || typeof header !== "string") return false;
  const expected = Buffer.from("Bearer " + key);
  const actual = Buffer.from(header);
  return expected.length === actual.length && timingSafeEqual(expected, actual);
}

async function readBody(req, limit, contentType, signal) {
  const length = Number(req.headers["content-length"] || 0);
  if (req.headers["transfer-encoding"] || !Number.isSafeInteger(length) || length < 0 || length > limit) throw failure(413);
  if (length && req.headers["content-type"] !== contentType) throw failure(415);
  const body = Buffer.alloc(length);
  let used = 0;
  function cancel() {
    body.fill(0);
    req.destroy(failure(410));
  }
  signal?.addEventListener("abort", cancel, {once: true});
  try {
    for await (const chunk of req) {
      try {
        if (used + chunk.length > length) throw failure(413);
        chunk.copy(body, used);
        used += chunk.length;
      } finally { chunk.fill(0); }
    }
    if (used !== length) throw failure(400);
    return body;
  } catch (error) {
    body.fill(0);
    throw error;
  } finally { signal?.removeEventListener("abort", cancel); }
}

// The worker also isolates native model initialization from HTTP lease checks.
function startModelWorker() {
  const worker = new Worker(new URL(import.meta.url), {workerData: "voice-lab"});
  let pending;
  function fail() {
    pending?.reject(failure(503));
    pending = undefined;
  }
  worker.on("error", fail);
  worker.on("exit", fail);
  worker.on("message", result => {
    const job = pending;
    pending = undefined;
    if (result.failed) job?.reject(failure(503));
    else if (job) job.resolve(result);
    else result.samples?.fill(0);
  });
  return {
    run(message, transfer = []) {
      if (pending) return Promise.reject(failure(409));
      return new Promise((resolve, reject) => {
        pending = {resolve, reject};
        worker.postMessage(message, transfer);
      });
    },
    stop() {
      fail();
      return worker.terminate();
    },
  };
}

async function serveModel() {
  const {createVoiceLabModel} = await import("./voice_lab_model.mjs");
  const model = await createVoiceLabModel();
  let profile = null;
  parentPort.on("message", async message => {
    try {
      if (message.op === "fit") {
        const {analysis, profile: fitted} = await model.fitVoice(
          {samples: message.samples, sampleRate: 16000}, message.purposes, message.promptId);
        profile = fitted;
        parentPort.postMessage({analysis, hasProfile: Boolean(profile)});
      } else if (message.op === "play" && profile) {
        const {samples, sampleRate} = await model.synthesize(profile, message.phraseId);
        if (sampleRate !== 24000 || !(samples instanceof Float32Array) || !samples.length ||
            samples.length > 24000 * 15 || !samples.every(v => Number.isFinite(v) && Math.abs(v) <= 1)) {
          samples?.fill(0);
          throw failure(503);
        }
        parentPort.postMessage({samples}, [samples.buffer]);
      } else throw failure(400);
    } catch {
      parentPort.postMessage({failed: true});
    } finally { message.samples?.fill(0); }
  });
}

const staticTypes = {"/": "text/html; charset=utf-8", "/voice.js": "text/javascript; charset=utf-8", "/microphone.js": "text/javascript; charset=utf-8", "/style.css": "text/css; charset=utf-8"};

// The terminal confirms one browser-generated key. A closed session cannot be reclaimed.
export function createVoiceLab({host, prompts, phrases, assets = new Map(),
                                clock = Date.now, makeWorker = startModelWorker, modelTimeout = MODEL_MS}) {
  let available = true;
  let pairing;
  const launchEnds = clock() + SESSION_MS;
  let session;
  function close() {
    available = false;
    pairing = undefined;
    if (!session) return;
    const previous = session;
    session = undefined;
    previous.key = null;
    previous.abort.abort();
    previous.worker?.stop();
    previous.worker = null;
    previous.purposes = null;
  }
  function sweep() {
    const now = clock();
    if ((available && now >= launchEnds) || (pairing && now >= pairing.end) ||
        (session && (now >= session.lease || now >= session.end))) close();
  }
  function requireCurrent(current) {
    sweep();
    if (!current || current !== session) throw failure(410);
  }
  async function compute(current, message, transfer) {
    current.busy = true;
    const timer = setTimeout(close, modelTimeout);
    try {
      const result = await current.worker.run(message, transfer);
      try { requireCurrent(current); } catch (error) { result.samples?.fill(0); throw error; }
      return result;
    } catch (error) {
      if (session === current) close();
      throw error;
    } finally {
      clearTimeout(timer);
      current.busy = false;
    }
  }
  const security = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; worker-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "microphone=(self), camera=(), display-capture=(), geolocation=()",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
  };
  async function handle(req, res) {
    const headers = req.headers;
    const origin = "http://" + host;
    const route = req.url;
    function reply(status, payload = "", type = "text/plain; charset=utf-8", complete) {
      if (res.destroyed) { complete?.(); return; }
      res.writeHead(status, {...security, "Content-Type": type});
      res.end(payload, complete);
    }
    const json = obj => reply(200, JSON.stringify(obj), "application/json");
    try {
      sweep();
      if (req.socket.remoteAddress !== "127.0.0.1" || headers.host !== host ||
          (headers.origin !== undefined && headers.origin !== origin)) throw failure(403);
      if (req.method === "GET" && assets.has(route)) {
        const allowedSite = route === "/" ? ["none", "same-origin"] : ["same-origin"];
        if (!allowedSite.includes(headers["sec-fetch-site"])) throw failure(403);
        if (route === "/" && (headers["sec-fetch-mode"] !== "navigate" || headers["sec-fetch-dest"] !== "document")) throw failure(403);
        if (route !== "/" && !["script", "audioworklet", "style"].includes(headers["sec-fetch-dest"])) throw failure(403);
        return reply(200, assets.get(route), staticTypes[route]);
      }
      if (req.method !== "POST" || !route.startsWith("/api/")) throw failure(404);
      if (headers.origin !== origin || headers["sec-fetch-site"] !== "same-origin" ||
          headers["sec-fetch-dest"] !== "empty" || !["cors", "same-origin"].includes(headers["sec-fetch-mode"])) throw failure(403);
      if (route === "/api/pair" || route === "/api/claim") {
        await readBody(req, 0);
        sweep();
        if (!available || !/^Bearer [A-Za-z0-9_-]{43}$/.test(headers.authorization || "")) throw failure(403);
        if (route === "/api/pair") {
          if (pairing) throw failure(409);
          pairing = {key: headers.authorization.slice(7), code: String(randomInt(100000, 1000000)),
            end: Math.min(launchEnds, clock() + 60000), errors: 0, approved: false, nextPoll: 0};
          return json({code: pairing.code, waitMs: pairing.end - clock()});
        }
        if (!pairing || !authorized(headers.authorization, pairing.key)) throw failure(403);
        if (!pairing.approved) {
          if (clock() < pairing.nextPoll) throw failure(429);
          pairing.nextPoll = clock() + 750;
          return reply(202);
        }
        available = false;
        pairing = undefined;
        session = {key: secret(), lease: clock() + LEASE_MS, end: clock() + SESSION_MS, phase: "new", busy: false, abort: new AbortController()};
        return json({key: session.key, lifetime: SESSION_MS});
      }
      if (route === "/api/withdraw" && pairing && authorized(headers.authorization, pairing.key)) {
        await readBody(req, 0);
        // A late pairing-key withdrawal must not close a session with a rotated key.
        if (!pairing || !authorized(headers.authorization, pairing.key)) throw failure(403);
        close();
        return reply(204);
      }
      const current = session;
      if (!current || !authorized(headers.authorization, current.key)) throw failure(403);
      if (route === "/api/withdraw" || route === "/api/heartbeat") {
        await readBody(req, 0);
        requireCurrent(current);
        if (route === "/api/withdraw") close();
        else current.lease = clock() + LEASE_MS;
        return reply(204);
      }
      res.on("close", () => { if (!res.writableEnded && session === current) close(); });
      if (route === "/api/consent") {
        const body = await readBody(req, 32, "text/plain;charset=UTF-8");
        requireCurrent(current);
        const choice = body.toString("utf8");
        if (current.phase !== "new") throw failure(409);
        if (!["v1:adult-self:analysis", "v1:adult-self:synthesis", "v1:adult-self:both"].includes(choice)) throw failure(400);
        current.purposes = {analysis: choice !== "v1:adult-self:synthesis", synthesis: choice !== "v1:adult-self:analysis"};
        const ids = Object.keys(prompts);
        current.promptId = ids[randomInt(ids.length)];
        current.phase = "ready";
        return json({prompt: prompts[current.promptId]});
      }
      if (route === "/api/fit") {
        if (current.phase !== "ready" || current.busy) throw failure(409);
        // Reserve the operation before awaiting any input. Only one take enters the model.
        current.phase = "reading";
        let body;
        try {
          body = await readBody(req, MAX_PCM_BYTES, "application/octet-stream", current.abort.signal);
          requireCurrent(current);
          if (body.length < 1920 * 4 || body.length % 4) throw failure(400);
          const samples = new Float32Array(body.buffer, body.byteOffset, body.length / 4);
          if (!samples.every(value => Number.isFinite(value) && Math.abs(value) <= 1)) throw failure(400);
          current.worker = makeWorker();
          const result = await compute(current, {op: "fit", samples, purposes: current.purposes, promptId: current.promptId}, [samples.buffer]);
          current.phase = "fitted";
          current.playable = current.purposes.synthesis && result.hasProfile;
          return json({analysis: current.purposes.analysis ? result.analysis : null, phrases: current.playable ? phrases : {}});
        } finally {
          if (body?.byteLength) body.fill(0);
          if (current.phase === "reading" && session === current) close();
        }
      }
      if (route === "/api/play") {
        if (current.phase !== "fitted" || !current.playable || current.busy) throw failure(409);
        const data = await readBody(req, 32, "text/plain;charset=UTF-8");
        requireCurrent(current);
        if (current.busy) throw failure(409);
        const phraseId = data.toString("utf8");
        if (!Object.hasOwn(phrases, phraseId)) throw failure(400);
        const {samples} = await compute(current, {op: "play", phraseId});
        const payload = Buffer.from(samples.buffer, samples.byteOffset, samples.byteLength);
        const clear = () => {
          samples.fill(0);
          current.abort.signal.removeEventListener("abort", clear);
          res.off("close", clear);
        };
        current.abort.signal.addEventListener("abort", clear, {once: true});
        res.once("close", clear);
        return reply(200, payload, "application/octet-stream", clear);
      }
      throw failure(404);
    } catch (error) {
      const status = error.status || 503;
      return reply(status, status === 503 ? "Local model unavailable." : "Request denied.");
    }
  }
  function approve(code) {
    sweep();
    if (!pairing || pairing.approved || !available) return false;
    if (code !== pairing.code) {
      if (++pairing.errors >= 3) close();
      return false;
    }
    pairing.approved = true;
    pairing.code = null;
    return true;
  }
  return {handle, sweep, close, approve};
}

async function start() {
  if (!process.stdin.isTTY || !process.stdout.isTTY) {
    process.stderr.write("Start the local voice lab in an interactive terminal.\n");
    process.exitCode = 1;
    return;
  }
  const {PROMPTS, PHRASES} = await import("./voice_lab_model.mjs");
  const assets = new Map();
  const files = [["/", "./voice_lab_ui/index.html"], ["/voice.js", "./voice_lab_ui/voice.js"],
    ["/style.css", "./voice_lab_ui/style.css"], ["/microphone.js", "../static/js/candidate-pcm-worklet.js"]];
  for (const [route, relative] of files) {
    const file = fileURLToPath(new URL(relative, import.meta.url));
    if (await realpath(file) !== file) throw failure(503);
    assets.set(route, await readFile(file));
  }
  let lab;
  const server = http.createServer({maxHeaderSize: 8192, requestTimeout: 8000, headersTimeout: 5000, connectionsCheckingInterval: 1000},
    (req, res) => lab.handle(req, res));
  server.maxConnections = 8;
  server.keepAliveTimeout = 3000;
  server.on("clientError", (_error, socket) => socket.destroy());
  server.on("error", () => { process.stderr.write("The local voice lab could not bind to loopback.\n"); process.exitCode = 1; });
  server.listen(0, "127.0.0.1", () => {
    const host = "127.0.0.1:" + server.address().port;
    lab = createVoiceLab({host, prompts: PROMPTS, phrases: PHRASES, assets});
    const timer = setInterval(lab.sweep, 1000);
    timer.unref();
    const terminal = createInterface({input: process.stdin, terminal: false});
    terminal.on("line", code => {
      const accepted = lab.approve(code.trim());
      process.stdout.write(accepted ? "Paired. Continue in that browser tab.\n" : "Code not accepted. Check the page or restart the lab.\n");
    });
    server.on("close", () => { clearInterval(timer); lab.close(); terminal.close(); });
    function shutdown() { lab.close(); server.close(); server.closeAllConnections(); }
    terminal.once("close", shutdown);
    process.once("SIGINT", shutdown);
    process.once("SIGTERM", shutdown);
    process.stdout.write("Open http://" + host + "/ on this device. Enter the six-digit code from that page here.\n");
  });
}

if (!isMainThread && workerData === "voice-lab") await serveModel();
else if (isMainThread && process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  start().catch(() => { process.stderr.write("The local voice lab could not start.\n"); process.exitCode = 1; });
}
