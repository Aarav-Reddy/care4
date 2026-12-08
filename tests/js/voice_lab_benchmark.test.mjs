import test from "node:test";
import assert from "node:assert/strict";
import { describe, distances, resample, wordErrors } from "../../scripts/benchmark_voice_lab.mjs";

function harmonic(hz, gain = 1) {
  return Float32Array.from({ length: 16000 }, (_, i) => {
    const angle = i * hz * Math.PI * 2 / 16000;
    return gain * (0.4 * Math.sin(angle) + 0.15 * Math.sin(angle * 2.0));
  });
}

test("resampling preserves a tone and clears its source samples", () => {
  const source = Float32Array.from({ length: 24000 }, (_, i) => 0.2 * Math.sin(i * 2 * Math.PI * 175 / 24000));
  const converted = resample({ samples: source, sampleRate: 24000 });
  assert.equal(converted.length, 16000);
  assert.ok(Math.abs(describe(converted).pitchHz - 175) < 0.5);
  assert.ok(source.every((sample) => sample === 0));
});

test("independent pitch estimator detects a three-semitone shift", () => {
  const normal = describe(harmonic(150));
  const raised = describe(harmonic(150 * 2 ** 0.25));
  assert.ok(Math.abs(normal.pitchHz - 150) < 0.5);
  assert.ok(Math.abs(distances(normal, raised).pitchSemitones - 3) < 0.05);
});

test("relative spectral shape is level invariant and sensitive to different sounds", () => {
  const base = describe(harmonic(160));
  const quieter = describe(harmonic(160, 0.2));
  assert.ok(distances(base, quieter).envelopeDb < 0.01);
  assert.ok(distances(base, describe(harmonic(220))).envelopeDb > 0.25);
  assert.throws(() => describe(new Float32Array(16000)), /No speech/);
});

test("intonation separates a rising line from the reverse at the same median pitch", () => {
  const up = new Float32Array(32000);
  up.set(harmonic(160)); up.set(harmonic(220),16000);
  const down = new Float32Array(32000);
  down.set(harmonic(220)); down.set(harmonic(160),16000);
  const a = describe(up), b = describe(down);
  assert.ok(distances(a,b).contourSemitones > 4);
  assert.equal(distances(a,a).contourSemitones,0);
  assert.ok(distances(describe(harmonic(150)), describe(harmonic(180))).contourSemitones < 0.05);
});

test("word error counts include deletions, substitutions, and insertions", () => {
  assert.deepEqual(wordErrors("Could you give me more time?", "could you give me more time"), { errors: 0, words: 6 });
  assert.deepEqual(wordErrors("please wait", ""), { errors: 2, words: 2 });
  assert.deepEqual(wordErrors("please wait", "please stop"), { errors: 1, words: 2 });
  assert.deepEqual(wordErrors("please wait", "please wait please"), { errors: 1, words: 2 });
});
