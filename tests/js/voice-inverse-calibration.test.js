const assert = require("node:assert/strict");
const childProcess = require("node:child_process");
const {existsSync} = require("node:fs");
const {syncBuiltinESMExports} = require("node:module");
const path = require("node:path");
const test = require("node:test");

const assets = path.resolve(__dirname, "../../.care4/voice-models");
const installed = existsSync(path.join(assets, "openvoice-v2/checkpoint.pth")) &&
  existsSync(path.join(assets, "reference-runtime/bin/python"));

function tone(index, sampleRate) {
  const samples = Float32Array.from({length: sampleRate / 2}, (_, i) => {
    const phase = 2 * Math.PI * i / sampleRate;
    return 0.2 * Math.sin(phase * (130 + index * 19)) + 0.11 * Math.cos(phase * (425 + index * 15));
  });
  return {sampleRate, samples};
}

test("native inverse calibration accepts browser-rate input and changes held-out PCM", {
  skip: installed ? false : "Optional OpenVoice model is unavailable", timeout: 60000,
}, async () => {
  const {createToneConverter} = await import("../../scripts/voice_neural_tone.mjs");
  const references = [0,1,2,3].map(i => tone(i, 16000));
  const matched = [2,3,4,5].map(i => tone(i, 24000));
  const challenge = tone(7, 24000);
  let fixed;
  let inverse;
  try {
    await assert.rejects(createToneConverter(references, "consensus", matched.slice(1)), /reference set/);
    fixed = await createToneConverter(references);
    const baseline = await fixed.convert(challenge);
    await fixed.close();
    inverse = await createToneConverter(references, "consensus", matched);
    assert.equal(inverse.calibrated, true);
    const result = await inverse.convert(challenge);
    assert.equal(result.sampleRate, 24000);
    assert.equal(result.samples.length, baseline.samples.length);
    assert.ok(result.samples.length >= 11000);
    assert.ok(result.samples.every(value => Number.isFinite(value) && Math.abs(value) <= 1));
    let maxDifference = 0;
    for (const [i, value] of result.samples.entries()) {
      maxDifference = Math.max(maxDifference, Math.abs(value - baseline.samples[i]));
    }
    assert.ok(maxDifference > 0.001);
  } finally {
    await Promise.all([fixed?.close(), inverse?.close()]);
  }
});

test("the previous native client argument layout returns identical fixed output", {
  skip: installed ? false : "Optional OpenVoice model is unavailable", timeout: 60000,
}, async context => {
  const {createToneConverter} = await import("../../scripts/voice_neural_tone.mjs");
  const takes = [tone(1,16000), tone(3,16000)];
  const text = tone(5,24000);
  const current = await createToneConverter(takes);
  let expected;
  try { expected = await current.convert(text); } finally { await current.close(); }

  const spawn = childProcess.spawn;
  const previous = context.mock.method(childProcess, "spawn", (file, args, options) => {
    assert.equal(args.at(-1), "fixed");
    return spawn(file, args.slice(0, -1), options);
  });
  syncBuiltinESMExports();
  let legacy;
  try {
    legacy = await createToneConverter(takes);
    assert.deepEqual(await legacy.convert(text), expected);
  } finally {
    await legacy?.close();
    previous.mock.restore();
    syncBuiltinESMExports();
  }
});
