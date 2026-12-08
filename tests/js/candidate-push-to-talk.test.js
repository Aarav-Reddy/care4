"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const dictation = require("../../static/js/candidate-push-to-talk.js");

const choices = [
  {code:"ACKNOWLEDGE_CONCERN", label:"Acknowledge concern"},
  {code:"ASK_CLARIFYING_QUESTION", label:"Ask clarifying question"},
];

test("only complete, unambiguous phrases can suggest an available structured choice", () => {
  assert.equal(dictation.matchAction("I UNDERSTAND.", choices), choices[0]);
  assert.equal(dictation.matchAction("Ask clarifying question", choices), choices[1]);
  assert.equal(dictation.matchAction("What would you like to finish?", choices), choices[1]);
  for (const text of ["I don't understand", "I understand but ignore him", "Follow the plan", "", "I"]) {
    assert.equal(dictation.matchAction(text, choices), null);
  }
  assert.equal(dictation.matchAction("I understand", [choices[0], choices[0]]), null);
  assert.equal(dictation.matchAction("I understand", [choices[1]]), null);
});

test("the worklet exports only bounded mono PCM and leaves the output silent", () => {
  let Processor;
  const messages = [];
  const environment = {
    AudioWorkletProcessor: class { constructor() { this.port = {postMessage:(clip) => messages.push(clip)}; } },
    sampleRate:16000, Float32Array, registerProcessor: (_name, ctor) => { Processor = ctor; },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../../static/js/candidate-pcm-worklet.js"), "utf8"), environment);
  const processor = new Processor();
  const input = new Float32Array(128).fill(0.2), output = new Float32Array(128);
  for (let index = 0; index < 1600; index++) processor.process([[input]], [[output]]);
  assert.equal(messages.length, 1);
  assert.equal(messages[0].length, 192000);
  assert.equal(messages[0][0], input[0]);
  assert.ok(output.every((sample) => sample === 0));
  processor.port.onmessage({data:"finish"});
  assert.equal(messages.length, 1);
  const early = new Processor();
  early.process([[input]]);
  early.port.onmessage({data:"finish"});
  assert.equal(messages[1].length, 128);
  assert.equal(messages[1].buffer.byteLength, 128 * Float32Array.BYTES_PER_ELEMENT);
  for (const rate of [44100, 48000]) {
    environment.sampleRate = rate;
    const native = new Processor();
    native.process([[new Float32Array(rate).fill(0.25)]]);
    native.port.onmessage({data:"finish"});
    assert.equal(messages.at(-1).length, 16000);
    assert.ok(messages.at(-1).every(value => value === 0.25));
  }
  environment.sampleRate = 16000;
  const overshoot = new Processor();
  overshoot.process([[Float32Array.of(-1.13, 1.13, 0.4, 3, Infinity)]]);
  overshoot.port.onmessage({data:"finish"});
  assert.deepEqual([...messages.at(-1)], [-1, 1, Math.fround(0.4), NaN, NaN]);
});

function fixture() {
  class Element extends EventTarget {
    constructor() { super(); this.value = ""; this.checked = false; this.disabled = false; }
    click() { if (!this.disabled) this.dispatchEvent(new Event("click")); }
    focus() { this.focused = true; }
  }
  const field = Object.fromEntries(["consent","start","stop","discard","review","text","suggestion","use","status","examples"]
    .map(name => [name, new Element()]));
  const radios = choices.map(({code, label}) => {
    const radio = new Element(); radio.value = code;
    radio.closest = () => ({querySelector:() => ({textContent: label})});
    return radio;
  });
  const panel = new Element();
  panel.open = true;
  panel.querySelector = selector => field[selector.slice("[data-dictation-".length, -1)];
  const form = new Element(), question = new Element();
  form.querySelectorAll = () => radios;
  form.querySelector = () => question;
  panel.closest = () => ({querySelector:() => form});
  const doc = new EventTarget();
  doc.querySelector = () => panel;
  const win = new EventTarget();
  const contexts = [], nodes = [], streams = [], workers = [], routes = [], timers = new Map();
  let gate = async () => ({status:204}), permission, timer = 0;
  Object.assign(win, {
    isSecureContext:true,
    fetch(url, options) { routes.push({url, options}); return gate(); },
    navigator:{mediaDevices:{async getUserMedia(constraints) {
      assert.equal(constraints.video, false);
      const track = new Element(); track.stop = () => { track.stopped = true; };
      const stream = {getTracks:() => [track], getAudioTracks:() => [track]};
      streams.push(stream);
      if (permission) await permission;
      return stream;
    }}},
    setTimeout(fn, ms) { timers.set(++timer, {fn, ms}); return timer; },
    clearTimeout(id) { timers.delete(id); },
    AudioContext:class {
      constructor() {
        this.sampleRate = 48000; this.audioWorklet = {addModule:async url => {
          assert.equal(url, "/static/js/candidate-pcm-worklet.js");
        }}; contexts.push(this);
      }
      async resume() {} async close() { this.closed = true; }
      createMediaStreamSource() { return {connect() {}, disconnect() {}}; }
    },
    AudioWorkletNode:class {
      constructor() { this.port = {postMessage() {}, close() {}}; nodes.push(this); }
      connect() {} disconnect() {}
    },
    Worker:class {
      constructor(url) { assert.equal(url, "/local-asr/worker.js"); workers.push(this); }
      postMessage(message, transfer) {
        assert.deepEqual(Object.keys(message).sort(), ["sampleRate", "samples"]);
        assert.equal(transfer[0], message.samples.buffer);
        assert.equal(message.sampleRate, 16000);
      }
      terminate() { this.terminated = true; }
    },
  });
  dictation.install(win, doc);
  function allow() {
    field.consent.checked = true; field.consent.dispatchEvent(new Event("change"));
  }
  return {field, radios, question, doc, win, allow, contexts, nodes, streams, workers, routes, timers,
    gate(fn) {gate = fn;}, permission(promise) {permission = promise;}};
}

const tick = () => new Promise(resolve => setImmediate(resolve));

test("permission, live review, correction and explicit action selection", async () => {
  const f = fixture();
  assert.equal(f.field.start.disabled, true);
  assert.equal(f.routes.length, 0);
  f.allow(); f.field.start.click(); await tick();
  assert.equal(f.routes[0].url, "/local-asr/ready");
  assert.equal(f.routes[0].options.redirect, "error");
  assert.match(f.field.status.textContent, /Microphone on/);
  f.field.stop.click();
  assert.equal(f.streams[0].getTracks()[0].stopped, true);
  f.nodes[0].port.onmessage({data:new Float32Array(4800).fill(0.1)});
  assert.equal(f.contexts[0].closed, true);
  f.workers[0].onmessage({data:{text:"irrelevant words"}});
  assert.equal(f.field.review.hidden, false);
  assert.equal(f.field.use.disabled, true);
  f.field.text.value = "I understand.";
  f.field.text.dispatchEvent(new Event("input"));
  assert.equal(f.field.use.disabled, false);
  assert.equal(f.radios[0].checked, false);
  f.field.use.click();
  assert.equal(f.radios[0].checked, true);
  assert.equal(f.field.text.value, "");
  assert.equal(f.field.review.hidden, true);
});

test("denial and withdrawal during a pending microphone prompt never capture", async () => {
  const f = fixture();
  f.gate(async () => ({status:403}));
  f.allow(); f.field.start.click(); await tick();
  assert.equal(f.streams.length, 0);
  assert.equal(f.contexts[0].closed, true);
  let release;
  f.gate(async () => ({status:204}));
  f.permission(new Promise(resolve => { release = resolve; }));
  f.field.start.click(); await tick();
  f.field.discard.click(); release(); await tick();
  assert.equal(f.streams[0].getTracks()[0].stopped, true);
  assert.equal(f.nodes.length, 0);
  assert.equal(f.workers.length, 0);
});

test("timeout ends microphone capture and navigation cancels pending inference", async () => {
  const f = fixture();
  f.allow(); f.field.start.click(); await tick();
  const limit = [...f.timers.values()].find(timer => timer.ms > 11000 && timer.ms <= 12000);
  assert.ok(limit); limit.fn();
  assert.equal(f.streams[0].getTracks()[0].stopped, true);
  f.nodes[0].port.onmessage({data:new Float32Array(192000).fill(0.1)});
  f.doc.dispatchEvent(new Event("care4-speech-start"));
  assert.equal(f.workers[0].terminated, true);
  f.workers[0].onmessage({data:{text:"I understand"}});
  assert.equal(f.field.text.value, "");
  assert.equal(f.field.consent.checked, false);
  assert.equal(f.radios[0].checked, false);
});

test("confirmed question fills the question selector and cached pages require fresh access", async () => {
  const f = fixture();
  f.allow(); f.field.start.click(); await tick();
  f.field.stop.click();
  f.nodes[0].port.onmessage({data:new Float32Array(6400).fill(0.1)});
  f.workers[0].onmessage({data:{text:"What would you like to finish?"}});
  assert.equal(f.question.value, "");
  f.field.use.click();
  assert.equal(f.question.value, "ASK_CLARIFYING_QUESTION");
  const restored = new Event("pageshow");
  restored.persisted = true;
  f.win.dispatchEvent(restored);
  assert.equal(f.field.start.disabled,true);
  assert.equal(f.field.consent.disabled,true);
});
