import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createHash} from "node:crypto";
import {once} from "node:events";
import {mkdtemp, readFile, realpath, rm, symlink, unlink, writeFile} from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import {setTimeout as delay} from "node:timers/promises";
import {fileURLToPath, pathToFileURL} from "node:url";
import vm from "node:vm";
import {adapterListeningPage, publishListeningPage, verifyListeningTrial} from "../../scripts/present_voice_weight_adapter.mjs";
import {encodeTrialWave} from "../../scripts/render_voice_accent_transfer.mjs";

const root = fileURLToPath(new URL("../../", import.meta.url));
const scratch = path.join(root, ".care4/tmp");
const speakers = ["kokoro", "kitten"];
const sentences = ["Please leave my glasses near the door.", "Do not put the warm towel on the chair."];
const arms = ["reference", "base-two", "base-six", "adapt-two", "adapt-six"];
const pairs = [["base-two", "adapt-two"], ["base-six", "adapt-six"], ["base-two", "base-six"], ["adapt-two", "adapt-six"]];
const labels = {"base-two":"Base with two readings", "base-six":"Base with six readings",
  "adapt-two":"Fitted with two readings", "adapt-six":"Fitted with six readings"};
const sum = value => createHash("sha256").update(value).digest("hex");

function modelPage() {
  const audio = new Map();
  const trials = ["Token weights", "Decoder weights"].map((label, trial) => ({label,
    cases:speakers.flatMap(speaker => sentences.map((text, index) => ({speaker, index, text,
      sounds:Object.fromEntries(arms.map(arm => {
        const key = [trial, speaker, index, arm].join("-"), data = Buffer.from(key).toString("base64");
        audio.set(key, data);
        return [arm, key];
      }))})))}));
  return adapterListeningPage(trials, audio);
}

function startControls(html) {
  const data = html.match(/<script type="application\/json" id="study-data">([\s\S]*?)<\/script>/u)[1];
  const code = html.match(/<script id="controls">([\s\S]*?)<\/script>/u)[1];
  class Element {
    attrs = new Map();
    events = new Map();
    options = [];
    value = "";
    textContent = "";
    paused = true;
    currentTime = 0;
    loadCount = 0;

    setAttribute(key, value) { this.attrs.set(key, value); }
    getAttribute(key) { return this.attrs.get(key) ?? null; }
    removeAttribute(key) { this.attrs.delete(key); }
    set src(value) { this.setAttribute("src", value); }
    add(option) { this.options.push(option); if (this.options.length === 1) this.value = option.value; }
    addEventListener(event, fn) { this.events.set(event, fn); }
    trigger(event) { return this.events.get(event)(); }
    pause() { this.paused = true; }
    play() { this.paused = false; return Promise.resolve(); }
    load() { this.loadCount++; }
  }
  const elements = new Map([...html.matchAll(/ id="([a-z-]+)"/gu)].map(match => [match[1], new Element()]));
  const el = id => elements.get(id);
  el("study-data").textContent = data;
  let randomCalls = 0;
  vm.runInNewContext(code, {document:{getElementById:el},
    Option:class { constructor(text, value) { Object.assign(this, {text, value}); } },
    crypto:{getRandomValues(bytes) { bytes[0] = randomCalls++ % 2; return bytes; }}});
  return {el, draws:() => randomCalls};
}

test("the isolated page keeps every comparison blind until Reveal and reselects cleanly", async () => {
  const html = modelPage();
  assert.equal(html.match(/<audio\b/gu).length, 1);
  assert.match(html, /connect-src 'none'/u);
  assert.match(html, /media-src data:/u);
  assert.doesNotMatch(html, /\b(?:href|src)="(?:https?:|\/\/)|\b(?:fetch|localStorage|sessionStorage|XMLHttpRequest)\b/u);
  const {el, draws} = startControls(html);
  const set = (id, index) => { el(id).value = String(index); el(id).trigger("change"); };
  const player = el("player");
  for (const trial of [0, 1]) for (const [source, speaker] of speakers.entries()) {
    for (const [index, text] of sentences.entries()) for (const [comparison, pair] of pairs.entries()) {
      const before = draws();
      for (const [id, value] of [["trial", trial], ["speaker", source], ["sentence", index], ["comparison", comparison]]) set(id, value);
      assert.equal(draws(), before + 4);
      assert.equal(player.getAttribute("src"), null);
      assert.equal(el("mapping").hidden, true);
      assert.equal(el("mapping").textContent, "");
      assert.equal(el("target-text").textContent, text);
      const order = (draws() - 1) % 2 ? pair.toReversed() : pair;
      for (const [id, arm] of [["play-reference", "reference"], ["play-a", order[0]], ["play-b", order[1]]]) {
        await el(id).trigger("click");
        assert.equal(player.getAttribute("src"),
          "data:audio/wav;base64," + Buffer.from([trial, speaker, index, arm].join("-")).toString("base64"));
        assert.equal(el(id).getAttribute("aria-pressed"), "true");
        assert.doesNotMatch(el("status").textContent, /base|fitted|reading/iu);
        assert.equal(el("mapping").hidden, true);
      }
      el("reveal").trigger("click");
      assert.equal(el("mapping").textContent, "A plays " + labels[order[0]] + ". B plays " + labels[order[1]] + ".");
      assert.equal(el("mapping").hidden, false);
      const count = draws();
      el("shuffle").trigger("click");
      assert.equal(draws(), count + 1);
      assert.equal(player.getAttribute("src"), null);
      assert.equal(player.paused, true);
      assert.equal(el("mapping").hidden, true);
    }
  }
});

test("the publisher embeds verified WAVs and replaces only the known previous page", async () => {
  const dir = await mkdtemp(path.join(scratch, "adapter-listen-test-"));
  try {
    const wave = encodeTrialWave({sampleRate:24000, samples:Float32Array.from({length:6000}, (_, i) => 0.2 * Math.sin(i))});
    const clips = [];
    for (const arm of arms) for (const speaker of speakers) for (const [index, text] of sentences.entries()) {
      const file = [speaker, arm, index].join("-") + ".wav";
      await writeFile(path.join(dir, file), wave, {mode:0o600});
      clips.push({arm, speaker, index, text, file, sha256:sum(wave)});
    }
    const audio = new Map(), manifest = {version:1, syntheticOnly:true, clips};
    const first = await verifyListeningTrial(dir, manifest, "Token weights", audio);
    assert.equal(audio.size, 1);
    assert.deepEqual(Buffer.from(audio.values().next().value, "base64"), wave);
    const primary = Buffer.from(adapterListeningPage([first], audio));
    const combined = Buffer.from(adapterListeningPage([first, {...first, label:"Decoder weights"}], audio));
    await publishListeningPage(dir, primary);
    await publishListeningPage(dir, combined, primary);
    const file = path.join(dir, "listen.html");
    assert.deepEqual(await readFile(file), combined);
    await publishListeningPage(dir, combined, primary);
    await writeFile(file, "local edits");
    await assert.rejects(publishListeningPage(dir, combined, primary), /local changes/u);
    assert.equal(await readFile(file, "utf8"), "local edits");
    await unlink(file);
    await symlink(clips[0].file, file);
    await assert.rejects(publishListeningPage(dir, combined, primary), {code:"ELOOP"});
    await writeFile(path.join(dir, clips[0].file), Buffer.alloc(wave.length));
    await assert.rejects(verifyListeningTrial(dir, manifest, "Decoder weights", audio), /hash mismatch/u);
  } finally { await rm(dir, {recursive:true, force:true}); }
});

async function exerciseOfflinePage() {
  const el = id => document.getElementById(id);
  const player = el("player");
  const data = JSON.parse(el("study-data").textContent);
  const expectedPairs = [["base-two","adapt-two"],["base-six","adapt-six"],["base-two","base-six"],["adapt-two","adapt-six"]];
  const labels = {"base-two":"Base with two readings","base-six":"Base with six readings",
    "adapt-two":"Fitted with two readings","adapt-six":"Fitted with six readings"};
  let played = 0, cases = 0;
  const check = (ok, label) => { if (!ok) throw Error(label); };
  async function until(fn) {
    const limit = performance.now() + 3000;
    while (performance.now() < limit) {
      if (fn()) return;
      await new Promise(resolve => setTimeout(resolve, 15));
    }
    throw Error("Audio did not play offline");
  }
  const change = (id, value) => { el(id).value = String(value); el(id).dispatchEvent(new Event("change")); };
  check(document.querySelectorAll("audio").length === 1, "Expected one player");
  for (const [trial, item] of data.trials.entries()) for (const [source, speaker] of data.speakers.entries()) {
    for (const index of [0,1]) for (const [mode, pair] of expectedPairs.entries()) {
      for (const [id, value] of [["trial",trial],["speaker",source],["sentence",index],["comparison",mode]]) change(id,value);
      const row = item.cases.find(r => r.speaker === speaker && r.index === index);
      check(player.paused && !player.hasAttribute("src") && el("mapping").hidden, "Old selection survived");
      check(el("target-text").textContent === row.text, "Incorrect target text");
      const sources = [];
      for (const id of ["play-reference", "play-a", "play-b"]) {
        el(id).click();
        await until(() => !player.paused && player.currentTime > 0.012);
        check(el(id).getAttribute("aria-pressed") === "true", "Missing selection");
        check(el("mapping").hidden && el("mapping").textContent === "", "Mapping shown before Reveal");
        check(!/base|fitted|reading/iu.test(el("status").textContent), "Playback leaked the arm");
        const src = player.getAttribute("src");
        check(src.startsWith("data:audio/wav;base64,"), "External audio source");
        check(Math.abs(player.duration - (atob(src.split(",")[1]).length - 44) / 48000) < 0.001, "Incorrect duration");
        sources.push(src.split(",")[1]);
        played++;
      }
      el("reveal").click();
      const display = el("mapping").textContent;
      const order = display.startsWith("A plays " + labels[pair[0]] + ".") ? pair : pair.toReversed();
      check(!el("mapping").hidden && display === "A plays " + labels[order[0]] + ". B plays " + labels[order[1]] + ".",
        "Incorrect reveal");
      check(["reference", ...order].every((arm, i) => sources[i] === data.audio[row.sounds[arm]]),
        "Playback did not match the sealed arm");
      el("shuffle").click();
      check(el("mapping").hidden && player.paused && !player.hasAttribute("src"), "Shuffle failed to clear Reveal");
      cases++;
    }
  }
  return {trials:data.trials.length, cases, played};
}

test("isolated offline Chrome plays every real trial comparison", {
  skip:process.env.CARE4_ADAPTER_OFFLINE_CHROME !== "1",
  timeout:90000,
}, async () => {
  const artifact = path.join(root, ".care4/voice-evaluation/weight-adapter-v1/listen.html");
  assert.equal(await realpath(artifact), artifact);
  const profile = await mkdtemp(path.join(scratch, "offline-adapter-"));
  const chrome = spawn("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", [
    "--headless=new", "--disable-background-networking", "--disable-component-update", "--disable-sync",
    "--disable-breakpad", "--disable-crash-reporter", "--disable-extensions", "--disable-default-apps",
    "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--use-mock-keychain",
    "--disable-features=MediaRouter,OptimizationHints,Translate", "--host-resolver-rules=MAP * ~NOTFOUND",
    "--autoplay-policy=no-user-gesture-required", "--mute-audio", "--remote-debugging-pipe",
    "--user-data-dir=" + path.join(profile, "profile"), "--disk-cache-dir=" + path.join(profile,"cache"),
    "--crash-dumps-dir=" + path.join(profile,"crash"), "about:blank",
  ], {stdio:["ignore","ignore","pipe","pipe","pipe"], env:{TMPDIR:profile, LANG:"en_US.UTF-8", PATH:"/usr/bin:/bin"}});
  const closed = once(chrome, "close").catch(() => {});
  const pending = new Map();
  let sequence = 0, received = "", diagnostic = "", outside = 0;
  chrome.stderr.setEncoding("utf8").on("data", chunk => { diagnostic = (diagnostic + chunk).slice(0, 1024); });
  let launchFailure;
  const stop = error => {
    const reason = error?.code || diagnostic.trim().split("\n")[0] || chrome.signalCode || chrome.exitCode || "no diagnostic";
    launchFailure = new Error("Chrome closed (" + reason + ")");
    for (const complete of pending.values()) complete({error:{message:launchFailure.message}});
    pending.clear();
  };
  chrome.on("error", stop);
  chrome.on("close", stop);
  chrome.stdio[3].on("error", stop);
  chrome.stdio[4].setEncoding("utf8").on("data", chunk => {
    received += chunk;
    let end;
    while ((end = received.indexOf("\0")) >= 0) {
      const message = JSON.parse(received.slice(0,end));
      received = received.slice(end+1);
      if (message.method === "Network.requestWillBeSent" && !/^(?:data:|file:)/u.test(message.params.request.url)) outside++;
      pending.get(message.id)?.(message);
      pending.delete(message.id);
    }
  });
  const rpc = (method, params, sessionId) => new Promise((resolve, reject) => {
    if (launchFailure) return reject(launchFailure);
    const id = ++sequence;
    const timer = setTimeout(() => { pending.delete(id); reject(Error("Offline Chrome timed out at " + method)); }, 60000);
    pending.set(id, reply => {
      clearTimeout(timer);
      if (reply.error) reject(Error(reply.error.message)); else resolve(reply.result);
    });
    chrome.stdio[3].write(JSON.stringify({id, method, params, sessionId}) + "\0");
  });
  try {
    const {targetId} = await rpc("Target.createTarget", {url:"about:blank"});
    const {sessionId} = await rpc("Target.attachToTarget", {targetId, flatten:true});
    await rpc("Network.enable", {}, sessionId);
    await rpc("Network.emulateNetworkConditions", {offline:true, latency:0, downloadThroughput:0, uploadThroughput:0}, sessionId);
    await rpc("Page.navigate", {url:pathToFileURL(artifact).href}, sessionId);
    let ready = false;
    for (let i = 0; i < 100 && !ready; i++) {
      const probe = await rpc("Runtime.evaluate", {expression:"document.querySelector('#comparison')?.options.length === 4",
        returnByValue:true}, sessionId);
      ready = probe.result.value;
      if (!ready) await delay(50);
    }
    assert.ok(ready, "The offline player did not initialize");
    const answer = await rpc("Runtime.evaluate", {expression:"(" + exerciseOfflinePage + ")()", returnByValue:true,
      awaitPromise:true, userGesture:true}, sessionId);
    assert.ok(!answer.exceptionDetails, answer.exceptionDetails?.exception?.description ?? "Browser checks failed");
    const {trials, cases, played} = answer.result.value;
    assert.ok(trials === 1 || trials === 2);
    assert.equal(cases, trials * 16);
    assert.equal(played, cases * 3);
    assert.equal(outside, 0);
    console.log(JSON.stringify({trials, cases, played, externalRequests:outside, offline:true}));
  } finally {
    chrome.kill("SIGTERM");
    await Promise.race([closed, delay(1500)]);
    if (chrome.exitCode === null && chrome.signalCode === null) chrome.kill("SIGKILL");
    await closed;
    assert.equal(await realpath(profile), profile);
    await rm(profile, {recursive:true, force:true});
  }
});
