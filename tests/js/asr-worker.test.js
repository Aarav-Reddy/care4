const assert = require("node:assert/strict");
const test = require("node:test");
const { decodeTranscript, normalizeSamples } = require("../../static/js/asr-worker.js");

function recording(length = 4000) {
  return {samples: Float32Array.from({length}, (_, i) => i % 2 ? 0.3 : -0.1), sampleRate: 16000};
}

function logits(ids) {
  const scores = new Float32Array(ids.length * 32);
  ids.forEach((id, index) => { scores[index * 32 + id] = 1; });
  return {data: scores, dims: [1, ids.length, 32]};
}

test("CTC keeps repeated letters separated by a blank, then inserts word boundaries", () => {
  assert.equal(decodeTranscript(logits([7,7,4,4,6,14,5,5,0,5,4,4,7])), "a tdee a");
  assert.equal(decodeTranscript(logits([10,4,17,27,15,15,0,15])), "i m'll");
  for (const output of [logits([0]), logits([4,0,4]), logits([0,0]), logits([])]) {
    assert.throws(() => decodeTranscript(output));
  }
  const invalid = logits([7]);
  invalid.data[1] = NaN;
  assert.throws(() => decodeTranscript(invalid));
});

test("recognition normalizes bounded, finite, non-silent 16 kHz mono PCM", () => {
  for (const length of [4000, 192000]) {
    const message = recording(length);
    const samples = normalizeSamples(message);
    assert.ok(Math.abs(samples[0] + 1) < 0.00001);
    assert.ok(Math.abs(samples[1] - 1) < 0.00001);
  }
  const invalid = recording();
  invalid.samples[0] = NaN;
  const excessive = recording();
  excessive.samples[2] = 1.1;
  for (const input of [
    recording(3999), recording(192001), {samples: new Float32Array(8000), sampleRate:16000},
    {...recording(), sampleRate: 44100}, {...recording(), url: "example.invalid"}, invalid, excessive,
  ]) assert.throws(() => normalizeSamples(input));
});
