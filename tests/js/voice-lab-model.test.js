"use strict";

const assert = require("node:assert/strict");
const {existsSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const {createSynthesizer} = require("../../static/js/kitten-worker.js");

test("pronunciation evidence must agree within the matched public voice", async () => {
  const {matchPronunciation} = await import("../../scripts/voice_lab_model.mjs");
  function sound(level) {
    return {shape:new Float64Array(14 * 16).fill(level), duration:0.4, pitch:160};
  }
  const observed = {prefix:sound(0), word:sound(0)};
  const plain = [{variant:"plain", prefix:sound(0), word:sound(0.1)},
    {variant:"plain", prefix:sound(1.1), word:sound(0.75)}];
  const alternate = [{variant:"non_rhotic", prefix:sound(0), word:sound(0.8)},
    {variant:"non_rhotic", prefix:sound(1.1), word:sound(0)}];
  // A different public voice has a closer word. Its carrier does not match.
  assert.equal(matchPronunciation("more", observed, plain, alternate), "plain");
  // If the matching voice lacks its alternate, another voice cannot supply it.
  alternate[0].word = null;
  assert.equal(matchPronunciation("more", observed, plain, alternate), null);
  // Whole-word distance now favors plain. The vowel region favors the alternate.
  plain[0].word = sound(0);
  plain[0].word.shape.fill(0.9, 6 * 16, 12 * 16);
  alternate[0].word = sound(0.75);
  assert.equal(matchPronunciation("more", observed, plain, alternate), null);
});

test("Kitten keeps the stock browser default and accepts a fitted row and speed", async () => {
  let captured;
  let closed = false;
  let disposed = 0;
  class Tensor {
    constructor(type, data) { this.data = data; }
    dispose() { disposed++; }
  }
  const session = {
    outputNames: ["wave"],
    async run(inputs) {
      captured = {style: inputs.style.data.slice(), speed: inputs.speed.data[0]};
      return {wave: new Tensor("float32", new Float32Array(6000))};
    },
    async release() { closed = true; },
  };
  const ort = {Tensor, InferenceSession: {create: async () => session}};
  const preset = new Float32Array(400 * 256);
  preset[5 * 256] = 0.4;
  const render = await createSynthesizer(ort, new Uint8Array(), preset);
  const original = await render("More.");
  assert.equal(original.samples.length, 1000);
  assert.equal(original.sampleRate, 24000);
  assert.ok(Math.abs(captured.style[0] - 0.4) < 1e-6);
  assert.ok(Math.abs(captured.speed - 0.8) < 1e-6);
  const fitted = new Float32Array(256).fill(0.9);
  await render("More.", "PLAIN.STANDARD.CLEAR", fitted, 1.1);
  assert.deepEqual(captured.style, fitted);
  assert.ok(Math.abs(captured.speed - 1.1) < 1e-6);
  assert.equal(disposed, 8);
  await assert.rejects(render("More.", undefined, fitted, Infinity));
  await assert.rejects(render("More.", undefined, Float32Array.of(0)));
  await render.close();
  assert.ok(closed);
});

const weightRoot = path.resolve(__dirname, "../../.care4/voice-models");
const installed = existsSync(path.join(weightRoot, "kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx")) &&
  existsSync(path.join(weightRoot, "wav2vec2-base-960h/model_q4.onnx"));

test("pinned local models gate content, isolate purposes, fit an unseen phrase and revoke", {
  skip: installed ? false : "Optional local Kitten and Wav2Vec2 models are unavailable",
  timeout: 180000,
}, async () => {
  const {createVoiceLabModel} = await import("../../scripts/voice_lab_model.mjs");
  const {estimatePitchHz} = await import("../../scripts/voice_lab_pitch.mjs");
  const model = await createVoiceLabModel();
  const both = {analysis:true, synthesis:true};
  const silence = {samples:new Float32Array(8000), sampleRate:16000};
  const clips = [];
  async function acceptedExample(id, mix, variant) {
    // The publisher's excitation uses random noise. An individual rendering
    // can legitimately trigger either the transcript gate or the distance margin.
    for (let trial = 0; trial < 3; trial++) {
      const example = await model.renderPublic(id, {mix, variant});
      clips.push(example);
      const result = await model.fitVoice(example, {analysis:true,synthesis:false}, id);
      assert.equal(result.profile, null);
      if (result.analysis.status === "match") {
        assert.equal(result.analysis.match, variant);
        return example;
      }
      assert.equal(result.analysis.status, "uncertain");
      assert.equal(result.analysis.match, null);
      assert.ok(result.analysis.reason);
    }
    assert.fail("No correct pronunciation match across three public renderings for " + id + "/" + variant);
  }
  try {
    await assert.rejects(model.fitVoice(silence, {analysis:false,synthesis:false}, "more"));
    await assert.rejects(model.fitVoice(silence, both, "__proto__"));
    await assert.rejects(model.fitVoice(silence, both, ["more"]));
    await assert.rejects(model.fitVoice({...silence, sampleRate:65536}, both, "more"));
    await assert.rejects(model.fitVoice({samples:Float32Array.of(0),sampleRate:16000}, both, "more"));
    const invalid = silence.samples.slice();
    invalid[0] = NaN;
    await assert.rejects(model.fitVoice({...silence, samples:invalid}, both, "more"));
    for (const level of [0, 1]) {
      const dismissed = await model.fitVoice({...silence, samples:silence.samples.fill(level)}, both, "more");
      assert.equal(dismissed.profile, null);
      assert.equal(dismissed.analysis.status, "uncertain");
      assert.equal(dismissed.analysis.match, null);
    }
    await assert.rejects(model.renderPublic("arbitrary text", {}));
    await assert.rejects(model.renderPublic("more", {mix:1.2}));
    const reference = await acceptedExample("more", 1, "plain");
    const wrong = await model.fitVoice(reference, both, "after");
    assert.equal(wrong.profile, null);
    assert.equal(wrong.analysis.status, "uncertain");
    const original = reference.samples.slice();
    const {profile, analysis: withheld} = await model.fitVoice(reference, {analysis:false,synthesis:true}, "more");
    assert.deepEqual(reference.samples, original);
    original.fill(0);
    assert.ok(profile);
    assert.equal(withheld, null);
    assert.equal(JSON.stringify(profile), "{}");
    await assert.rejects(model.synthesize({}, "wait"));
    await assert.rejects(model.synthesize(profile, "more"));
    await assert.rejects(model.synthesize(profile, "arbitrary text"));
    const generated = await model.synthesize(profile, "wait");
    const baseline = await model.renderPublic("wait", {mix:0});
    const heldOut = await model.renderPublic("wait", {mix:1});
    clips.push(generated, baseline, heldOut);
    assert.ok(generated.samples.length > 2400 && generated.samples.every(x => Number.isFinite(x) && Math.abs(x) <= 1));
    assert.ok(generated.samples.some(x => Math.abs(x) > 0.05));
    const pitches = [generated, baseline, heldOut].map(a => estimatePitchHz(a.samples, a.sampleRate));
    assert.ok(pitches.every(hz => Number.isFinite(hz) && hz > 0));
    assert.ok(Math.abs(pitches[0] - pitches[2]) < Math.abs(pitches[1] - pitches[2]));
    assert.ok(model.revoke(profile));
    assert.equal(model.revoke(profile), false);
    await assert.rejects(model.synthesize(profile, "wait"));
    await acceptedExample("more", 0, "non_rhotic");
    await acceptedExample("after", 0, "broad_a");
  } finally {
    for (const clip of clips) clip.samples.fill(0);
    await model.close();
    await model.close();
  }
  await assert.rejects(model.fitVoice(silence, both, "more"));
});
