"use strict";

// Opt-in regression driver. The Python fixture supplies a new profile and only synthetic recordings.
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {readFileSync} = require("node:fs");
const {setTimeout: wait} = require("node:timers/promises");
const input = JSON.parse(readFileSync(0, "utf8"));
const chrome = spawn(input.chrome, [
  "--headless=new", "--disable-background-networking", "--disable-component-update", "--disable-sync",
  "--disable-breakpad", "--disable-crash-reporter", "--disable-extensions", "--disable-default-apps",
  "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--use-mock-keychain",
  "--disable-features=MediaRouter,OptimizationHints,Translate",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
  "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
  "--autoplay-policy=no-user-gesture-required", "--remote-debugging-pipe",
  "--user-data-dir=" + input.profile, "--disk-cache-dir=" + input.cache,
  "--crash-dumps-dir=" + input.crash, "about:blank",
], {stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"]});

let tab, messageId = 0, received = "", closed = false, external = 0;
const requests = [];
const started = Date.now();
const elapsed = () => Math.round((Date.now() - started)/1000);
const pending = new Map();
const exit = once(chrome, "exit");
function closePending() {
  closed = true;
  for (const callback of pending.values()) callback({error: true});
  pending.clear();
}
chrome.on("exit", closePending);
chrome.on("error", closePending);
chrome.stdio[3].on("error", closePending);
function rpc(method, params = {}, sessionId) {
  if (closed) return Promise.reject(Error("Chrome exited"));
  return new Promise((resolve, reject) => {
    const id = ++messageId;
    const timer = setTimeout(() => reject(Error("Browser timeout on " + method)), 10000);
    pending.set(id, message => {
      clearTimeout(timer);
      if (message.error) reject(Error("Browser command failed: " + method));
      else resolve(message.result);
    });
    chrome.stdio[3].write(JSON.stringify({id, method, params, sessionId}) + "\0");
  });
}
function observe(message) {
  if (message.id) {
    pending.get(message.id)?.(message);
    pending.delete(message.id);
  } else if (message.method === "Network.requestWillBeSent") {
    const url = new URL(message.params.request.url);
    if (["http:", "https:"].includes(url.protocol) && url.origin !== input.origin) external++;
  } else if (message.method === "Network.responseReceived") {
    const path = new URL(message.params.response.url).pathname;
    if (path.startsWith("/my-voice/") || path.endsWith("pcm-worklet.js")) {
      requests.push([path, message.params.response.status]);
      if (!path.endsWith("heartbeat/")) console.log("Local response", elapsed(), path, message.params.response.status);
    }
  }
}
chrome.stdio[4].setEncoding("utf8").on("data", chunk => {
  received += chunk;
  let end;
  while ((end = received.indexOf("\0")) >= 0) {
    observe(JSON.parse(received.slice(0, end)));
    received = received.slice(end + 1);
  }
});
async function evaluate(expression) {
  const reply = await rpc("Runtime.evaluate", {expression, returnByValue: true}, tab);
  if (reply.exceptionDetails) throw Error("Browser evaluation failed");
  return reply.result.value;
}
async function until(condition, stage, seconds = 25) {
  const deadline = Date.now() + seconds * 1000;
  do {
    if (await evaluate(condition)) return;
    if (stage === "voice fitting" || stage === "synthetic playback") {
      const stopped = await evaluate('document.querySelector("#voice-withdraw")?.disabled');
      if (stopped) throw Error("Session stopped during " + stage);
    }
    await wait(200);
  } while (Date.now() < deadline);
  throw Error("Timeout at " + stage);
}
async function click(selector) {
  const point = await evaluate(`(() => {
    const element = document.querySelector(${JSON.stringify(selector)});
    if (!element || element.disabled) return null;
    element.scrollIntoView({block: "center", behavior: "instant"});
    const box = element.getBoundingClientRect();
    const x = box.x + box.width/2, y = box.y + box.height/2;
    return element.contains(document.elementFromPoint(x,y)) ? {x,y} : null;
  })()`);
  assert.ok(point, "Missing active control " + selector);
  for (const type of ["mousePressed", "mouseReleased"]) {
    await rpc("Input.dispatchMouseEvent", {type, ...point, button: "left", clickCount: 1}, tab);
  }
}

// This function runs inside the fresh page. It exercises the real app worklet and playback code.
function instrument(fixtures) {
  const qa = window.voicePracticeCheck = {
    contexts: [], tracks: [], finished: 0, outputs: [], takes: 0, violations: 0,
    nativeFakeDevice: false, nativeFailure: null, visibility: [], clicked: [],
  };
  document.addEventListener("visibilitychange", () => qa.visibility.push([Math.round(performance.now()/1000),document.visibilityState]));
  document.addEventListener("click", event => { if (event.target.id) qa.clicked.push(event.target.id); }, true);
  document.addEventListener("securitypolicyviolation", () => qa.violations++);
  const resume = AudioContext.prototype.resume;
  AudioContext.prototype.resume = function(...args) {
    qa.contexts.push(this);
    return resume.apply(this, args);
  };
  const fixtureSources = new WeakSet();
  const start = AudioBufferSourceNode.prototype.start;
  AudioBufferSourceNode.prototype.start = function(...args) {
    if (!fixtureSources.has(this) && this.buffer) {
      const data = this.buffer.getChannelData(0);
      const output = {samples: data.length, rate: this.buffer.sampleRate,
        audible: data.some(value => Math.abs(value) > 0.01), sha256: null};
      qa.outputs.push(output);
      // Hash only this test's synthetic playback. The product does not compute this value.
      crypto.subtle.digest("SHA-256", data).then(hash => {
        output.sha256 = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,"0")).join("");
      });
    }
    return start.apply(this, args);
  };
  const capture = MediaDevices.prototype.getUserMedia;
  MediaDevices.prototype.getUserMedia = async function(...args) {
    try {
      const nativeStream = await capture.apply(this, args);
      qa.nativeFakeDevice = true;
      for (const track of nativeStream.getTracks()) { qa.tracks.push(track); track.stop(); }
    } catch (error) {
      // Some headless builds lack a native fake device. Report that outcome separately.
      qa.nativeFailure = error.name;
    }
    const clip = fixtures[qa.takes++];
    if (!clip) throw Error("Unexpected microphone request");
    const context = new AudioContext();
    const bytes = Uint8Array.from(atob(clip.data), char => char.charCodeAt(0));
    const samples = new Int16Array(bytes.buffer);
    const buffer = context.createBuffer(1, samples.length, clip.sampleRate);
    buffer.copyToChannel(Float32Array.from(samples, sample => sample / 32768), 0);
    samples.fill(0);
    const source = context.createBufferSource();
    const output = context.createMediaStreamDestination();
    source.buffer = buffer;
    fixtureSources.add(source);
    source.connect(output);
    const track = output.stream.getAudioTracks()[0];
    qa.tracks.push(track);
    const stop = track.stop.bind(track);
    track.stop = () => { stop(); source.stop(); context.close().catch(() => {}); };
    await context.resume();
    source.addEventListener("ended", () => qa.finished++, {once: true});
    source.start(context.currentTime + 0.35);
    return output.stream;
  };
}

async function exercise() {
  const {targetId} = await rpc("Target.createTarget", {url: "about:blank"});
  tab = (await rpc("Target.attachToTarget", {targetId, flatten: true})).sessionId;
  for (const method of ["Network.enable", "Page.enable", "Runtime.enable"]) await rpc(method, {}, tab);
  await rpc("Page.bringToFront", {}, tab);
  await rpc("Page.addScriptToEvaluateOnNewDocument",
    {source: "(" + instrument.toString() + ")(" + JSON.stringify(input.fixtures) + ");"}, tab);
  const cookie = await rpc("Network.setCookie", {name: input.cookie, value: input.session,
    url: input.origin, path: "/", httpOnly: true, sameSite: "Strict"}, tab);
  assert.ok(cookie.success);
  await rpc("Page.navigate", {url: input.origin + "/my-voice/"}, tab);
  await until('document.readyState === "complete" && !!document.querySelector("#voice-practice")', "practice page");
  const total = input.extended ? 6 : 2;
  assert.equal(input.fixtures.length, total);
  const steps = ["self", "analysis", "synthesis", ...(input.extended ? ["extended"] : []),
    ...(input.compare ? ["compare"] : []), ...(input.trial ? ["trial"] : []), "grant", "begin"];
  for (const id of steps) await click("#voice-" + id);
  for (let index = 1; index <= total; index++) {
    await until('!document.querySelector("#voice-record").disabled && document.querySelector("#voice-progress")' +
      '.textContent.startsWith("Reading ' + index + ' ")', "reading ready");
    await click("#voice-record");
    await until("voicePracticeCheck.finished >= " + index, "synthetic reading");
    await wait(250);
    await click("#voice-stop");
  }
  await until('!document.querySelector("#voice-playback").hidden', "voice fitting", 220);
  const reference = await evaluate('document.querySelector("#voice-reference").textContent');
  assert.ok(reference.length > 5 && !reference.includes("unavailable"), "Missing whole-reading assessment");
  const enrollment = await evaluate('document.querySelector("#voice-enrollment").textContent');
  if (input.extended) assert.match(enrollment, /Care4 used [3-6] of 6 readings/);
  await click("#voice-text");
  await rpc("Input.insertText", {text: "Bring the green blanket tomorrow."}, tab);
  await click("#voice-play");
  if (input.compare) {
    await until('!document.querySelector("#voice-versions").hidden', "paired synthesis", 70);
    assert.equal(await evaluate('document.querySelector("#voice-play-six").textContent.includes("experimental")'), Boolean(input.trial));
    await click("#voice-play-two");
  }
  await until("voicePracticeCheck.outputs.some(x => x.audible && x.rate === 24000)", "synthetic playback", 60);
  if (input.compare) {
    await click("#voice-play-six");
    await until("voicePracticeCheck.outputs.filter(x => x.audible && x.rate === 24000).length === 2", "six-reading playback");
    assert.equal(await evaluate('document.querySelector("#voice-text").value'), "Bring the green blanket tomorrow.");
    await until("voicePracticeCheck.outputs.length === 2 && voicePracticeCheck.outputs.every(x => x.sha256)", "synthetic clip identity");
    assert.equal(await evaluate("new Set(voicePracticeCheck.outputs.map(x=>x.sha256)).size"), 2);
  }
  await click("#voice-withdraw");
  await until('document.querySelector("#voice-playback").hidden && !document.querySelector("#voice-text").value' +
    ' && !document.querySelector("#voice-reference").textContent', "withdrawal");
  await wait(400);
  const result = await evaluate(`(() => {
    const q = voicePracticeCheck;
    return {nativeFakeDevice: q.nativeFakeDevice, nativeFailure: q.nativeFailure,
      sampleRates: q.contexts.map(c => c.sampleRate), tracks: q.tracks.map(t => t.readyState),
      takes: q.takes, outputs: q.outputs, violations: q.violations};
  })()`);
  assert.ok(result.tracks.length >= 2 && result.tracks.every(state => state === "ended"));
  assert.equal(result.takes, total);
  assert.equal(result.violations, 0);
  assert.equal(external, 0);
  const endpoints = {};
  for (const [action, count, status] of [["enroll", 1, 200], ["reading", total, 200],
    [input.compare ? "compare" : "play", 1, 200], ["withdraw", 1, 204]]) {
    const hits = requests.filter(([path, code]) => path === "/my-voice/api/" + action + "/" && code === status).length;
    assert.equal(hits, count);
    endpoints[action] = {count: hits, status};
  }
  console.log("PASS isolated browser voice practice", JSON.stringify({...result, endpoints, external, reference, enrollment, trial:Boolean(input.trial)}));
}
exercise().catch(async error => {
  console.error("FAIL", error.message);
  if (tab) {
    const stage = await evaluate(`({status:document.querySelector("#voice-status")?.textContent,
      progress:document.querySelector("#voice-progress")?.textContent, enrollment:document.querySelector("#voice-enrollment")?.textContent,
      clicks:window.voicePracticeCheck?.clicked, visibility:window.voicePracticeCheck?.visibility})`).catch(() => null);
    console.error("Last synthetic session status", elapsed(), stage);
  }
  process.exitCode = 1;
}).finally(async () => {
  await rpc("Browser.close").catch(() => {});
  await Promise.race([exit.catch(() => {}), wait(2000)]);
  if (chrome.exitCode === null) chrome.kill();
});
