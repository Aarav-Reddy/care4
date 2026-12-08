import assert from "node:assert/strict";
import test from "node:test";
import {alignWords, describeSegment, trialName, validateManifest, wordDistance} from "../../scripts/measure_qwen_adapter_words.mjs";

const labels = "    |etaonihsrdlumwcfgypbvk'xjqz";
const fixture = {speaker:"kokoro", arm:"base-two", index:1, text:"Do not put the warm towel on the chair.",
  file:"kokoro-base-two-1.wav", sha256:"b".repeat(64)};

test("the CLI selects only the allowlisted trial directories", () => {
  assert.equal(trialName([]), "weight-adapter-v1");
  assert.equal(trialName(["--decoder"]), "decoder-adapter-v1");
  assert.equal(trialName(["--anchor"]), "anchor-adapter-v1");
  assert.throws(() => trialName(["../weight-adapter-v1"]));
  assert.throws(() => trialName(["--decoder", "--decoder"]));
  assert.throws(() => trialName(["--decoder", "--anchor"]));
});

test("the adapter experiment accepts only known, unique, hashed fixture names", () => {
  const manifest = clips => ({version:1, syntheticOnly:true, clips});
  assert.deepEqual(validateManifest(manifest([fixture])).get("kokoro-base-two-1"), fixture);
  assert.throws(() => validateManifest(manifest([fixture, fixture])));
  assert.throws(() => validateManifest(manifest([{...fixture, file:"../kokoro-base-two-1.wav"}])));
  assert.throws(() => validateManifest(manifest([{...fixture, index:-1, text:undefined}])));
  assert.throws(() => validateManifest(manifest([{...fixture, text:"Do not open the blue door."}])));
});

test("exact CTC word paths honor blank-separated repeated symbols and reject unrelated speech", () => {
  const letters = [..."look|here"];
  const data = new Float32Array(32 * 40).fill(-8);
  for (let i = 0; i < 40; i++) data[i * 32] = 4;
  for (const [i, letter] of letters.entries()) data[(3 + 3 * i) * 32 + labels.indexOf(letter)] = 8;
  const logits = {dims:[1, 40, 32], data};
  assert.deepEqual(alignWords(logits, ["look", "here"], 12800), [
    {word:"look", start:0, end:5000},
    {word:"here", start:5000, end:10760},
  ]);
  assert.equal(alignWords(logits, ["look", "there"], 12800), null);
});

test("the acoustic distance is level insensitive, symmetric, and detects a changed spectrum", () => {
  const tone = (frequency, amplitude, seconds) => Float32Array.from({length:16000 * seconds}, (_, index) =>
    amplitude * Math.sin(2 * Math.PI * frequency * index / 16000));
  const start = tone(500, 0.25, 0.20);
  const louder = tone(500, 0.75, 0.20);
  const durationChange = tone(500, 0.75, 0.33);
  const frequencyChange = tone(2250, 0.25, 0.20);
  const a = describeSegment(start, 0, start.length);
  const b = describeSegment(durationChange, 0, durationChange.length);
  const c = describeSegment(frequencyChange, 0, frequencyChange.length);
  assert.equal(wordDistance(a.shape, a.shape), 0);
  assert.equal(wordDistance(a.shape, c.shape), wordDistance(c.shape, a.shape));
  assert.ok(wordDistance(a.shape, describeSegment(louder, 0, louder.length).shape) < 1e-5);
  assert.ok(wordDistance(a.shape, b.shape) < 0.1 * wordDistance(a.shape, c.shape));
  assert.ok(wordDistance(a.shape, c.shape) > 0.25);
  assert.equal(describeSegment(new Float32Array(2000), 0, 2000), null);
});
