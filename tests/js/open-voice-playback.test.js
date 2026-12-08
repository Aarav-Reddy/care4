"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
require("../../static/js/open-voice-playback.js");

function setup(style, fetch) {
  const workers = [];
  const contexts = [];
  const timers = new Map();
  let timerId = 0;
  let failures = 0;
  const window = {
    fetch,
    location: {pathname: "/simulations/sessions/00000000-0000-0000-0000-000000000000/"},
    setTimeout(callback, delay) {
      timers.set(++timerId, {callback, delay});
      return timerId;
    },
    clearTimeout(id) { timers.delete(id); },
    Worker: class {
      constructor(url, options) {
        assert.equal(url, "/local-voice/worker.js");
        assert.deepEqual(options, {type: "module"});
        this.messages = [];
        workers.push(this);
      }
      postMessage(message) { this.messages.push(message); }
      terminate() { this.terminated = true; }
    },
    AudioContext: class {
      constructor() {
        this.state = "suspended";
        this.destination = {};
        this.sources = [];
        contexts.push(this);
      }
      async resume() { this.state = "running"; }
      async suspend() { this.state = "suspended"; }
      async close() { this.state = "closed"; }
      createBuffer(channels, length, rate) {
        assert.equal(channels, 1);
        assert.equal(rate, 24000);
        return {copyToChannel(samples, channel) {
          assert.equal(samples.length, length);
          assert.equal(channel, 0);
        }};
      }
      createGain() { return {gain: {}, connect() {}, disconnect() {}}; }
      createBufferSource() {
        const source = {
          playbackRate: {}, connect() {}, disconnect() {},
          start() { this.started = true; }, stop() { this.stopped = true; },
        };
        this.sources.push(source);
        return source;
      }
    },
  };
  const backend = globalThis.Care4OpenVoicePlayback.create(
    window, new Set(["Approved dialogue."]), () => { failures += 1; },
    undefined, style, style && "plan",
  );
  const utterance = new backend.Utterance("Approved dialogue.");
  utterance.rate = 0.9;
  utterance.volume = 0.75;
  return {backend, utterance, workers, contexts, timers, failures: () => failures};
}

const audio = () => ({samples: new Float32Array([0.1, -0.1]), sampleRate: 24000});

test("withdrawal stops a paused stock voice before resume", async () => {
  const style = "NON_RHOTIC.LONG.SOFT_ENDING";
  let authorized = true;
  let requests = 0;
  const {backend, utterance, workers, contexts, failures} = setup(style, async () => {
    requests++;
    return {ok: authorized, json: async () => ({plan: "plan", style})};
  });
  backend.activate();
  backend.synthesis.speak(utterance);
  await new Promise(setImmediate);
  assert.deepEqual(workers[0].messages, [{text: utterance.text, style}]);
  await workers[0].onmessage({data: audio()});
  assert.equal(contexts[0].sources[0].started, true);
  backend.synthesis.pause();
  authorized = false;
  backend.synthesis.resume();
  await new Promise(setImmediate);
  assert.equal(requests, 3);
  assert.equal(failures(), 1);
  assert.equal(contexts[0].state, "closed");
  assert.equal(contexts[0].sources[0].stopped, true);
});

test("model starts on explicit play and ignores text outside the current plan", async () => {
  const {backend, utterance, workers, contexts} = setup();
  assert.equal(workers.length, 0);
  assert.equal(contexts.length, 0);
  assert.throws(() => backend.synthesis.speak(utterance));
  backend.activate();
  assert.equal(contexts[0].state, "running");
  assert.throws(() => backend.synthesis.speak(new backend.Utterance("Other text")));
  assert.equal(workers.length, 0);
  backend.synthesis.speak(utterance);
  assert.deepEqual(workers[0].messages, [{text: "Approved dialogue."}]);
  backend.synthesis.pause();
  workers[0].onmessage({data: audio()});
  await Promise.resolve();
  assert.equal(contexts[0].sources.length, 0);
  backend.synthesis.resume();
  await Promise.resolve();
  const [source] = contexts[0].sources;
  assert.equal(source.started, true);
  assert.equal(source.playbackRate.value, 0.9);
  let ended = 0;
  utterance.addEventListener("end", () => { ended += 1; });
  source.onended();
  assert.equal(ended, 1);
  backend.synthesis.cancel();
  assert.equal(contexts[0].state, "closed");
  assert.equal(workers[0].terminated, true);
});

test("cancel drops pending inference and stops audible output", () => {
  const {backend, utterance, workers, contexts} = setup();
  backend.activate();
  backend.synthesis.speak(utterance);
  backend.synthesis.cancel();
  workers[0].onmessage({data: audio()});
  assert.equal(contexts[0].sources.length, 0);

  backend.activate();
  backend.synthesis.speak(utterance);
  workers[1].onmessage({data: audio()});
  backend.synthesis.cancel();
  assert.equal(contexts[1].sources[0].stopped, true);
  assert.equal(workers[1].terminated, true);
});

test("invalid output, worker errors and timeouts release all resources", () => {
  for (const failure of ["rate", "empty", "format", "non-finite", "fatal", "timeout"]) {
    const {backend, utterance, workers, contexts, timers, failures} = setup();
    backend.activate();
    backend.synthesis.speak(utterance);
    let errors = 0;
    utterance.addEventListener("error", () => { errors += 1; });
    if (failure === "fatal") workers[0].onerror();
    else if (failure === "timeout") {
      [...timers.values()].find((timer) => timer.delay === 180000).callback();
    } else {
      const result = audio();
      if (failure === "rate") result.sampleRate = 16000;
      if (failure === "empty") result.samples = new Float32Array();
      if (failure === "format") result.samples = [0.1];
      if (failure === "non-finite") result.samples[0] = NaN;
      workers[0].onmessage({data: result});
    }
    assert.equal(errors, 1, failure);
    assert.equal(failures(), 1);
    assert.equal(timers.size, 0);
    assert.equal(backend.synthesis.getVoices().length, 0);
    assert.equal(workers[0].terminated, true);
    assert.equal(contexts[0].state, "closed");
    assert.equal(contexts[0].sources.length, 0);
  }
});
