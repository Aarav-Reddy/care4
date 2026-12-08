const assert = require("node:assert/strict");
const test = require("node:test");

test("the listening comparison equalizes gain, preserves pauses and does not clip", async () => {
  const {comparisonWave} = await import("../../scripts/voice_listening_comparison.mjs");
  const n = 12000;
  const clips = [1,0.1,0.01].map(g => ({sampleRate:24000, samples:Float32Array.from({length:n}, (_,i) =>
    (i > 1200 ? g * Math.sin(i*0.11) : 0))}));
  const before = clips.map(c => c.samples.slice());
  const {wav} = comparisonWave(clips);
  const pause = 15600;
  for (let i = 0; i < n; i++) {
    const a = wav.readInt16LE(44+2*i);
    assert.ok(Math.abs(a) < 32767);
    for (const k of [1,2]) assert.ok(Math.abs(a-wav.readInt16LE(44+2*(k*(n+pause)+i))) <= 1);
  }
  assert.equal(wav.subarray(44+2*n,44+2*(n+pause)).some(Boolean),false);
  assert.deepEqual(clips.map(c => c.samples),before);
  clips[0].samples.fill(0);
  assert.throws(() => comparisonWave(clips),/No audible speech/);
});
