import assert from "node:assert/strict";
import test from "node:test";
import {packTakes, selectContextPair, unpackPair} from "../../scripts/benchmark_voice_qwen_trial.mjs";
import {enrollment} from "../../scripts/benchmark_voice_browser_fixtures.mjs";

test("the Qwen comparison sends all six readings with their original script and shared seeds", () => {
  const takes = Object.keys(enrollment).map((promptId, index) =>
    ({promptId, sampleRate:16000, samples:new Float32Array(4000).fill(index / 8)}));
  const bytes = packTakes(takes, ["A new sentence."], [63000]);
  const size = bytes.readUInt32LE(0);
  assert.deepEqual(JSON.parse(bytes.subarray(4, 4 + size)), {
    referenceTexts:Object.values(enrollment), sentences:["A new sentence."], seeds:[63000],
  });
  let offset = 4 + size;
  for (const [index] of takes.entries()) {
    assert.equal(bytes.readUInt32LE(offset), 16000);
    assert.equal(bytes.readUInt32LE(offset + 4), 4000);
    assert.equal(bytes.readFloatLE(offset + 8), index / 8);
    offset += 8 + 4000 * 4;
  }
  assert.equal(bytes.length, offset);
  assert.throws(() => packTakes(takes.toReversed(), ["A new sentence."], [63000]));
});

test("passages cover complementary target sounds with stable ties", () => {
  const scripts = ["Me.", "Me.", "Cup.", "Fish."];
  assert.deepEqual(selectContextPair("Fish cup.", scripts), [2, 3]);
  assert.deepEqual(selectContextPair("Me.", scripts), [0, 1]);
  assert.deepEqual(selectContextPair("Fish cup.", scripts.slice(0, 2)), [0, 1]);
  const takes = Object.keys(enrollment).map(promptId => ({promptId,sampleRate:16000,samples:new Float32Array(4000)}));
  const bytes = packTakes(takes, ["Fish cup."], [63000], true);
  const header = JSON.parse(bytes.subarray(4, 4 + bytes.readUInt32LE(0)));
  assert.deepEqual(header.contextPairs, [selectContextPair("Fish cup.", Object.values(enrollment))]);
});

test("Qwen responses must contain two complete, bounded 24 kHz renditions per sentence", () => {
  const wave = Buffer.alloc(8 + 6000 * 4);
  wave.writeUInt32LE(24000, 0);
  wave.writeUInt32LE(6000, 4);
  const second = Buffer.from(wave);
  second.writeFloatLE(0.75, 8);
  const pair = Buffer.concat([wave, second]);
  const rows = unpackPair(pair, [1]);
  assert.deepEqual(rows.map(r => [r.text, r.arm, r.samples[0]]), [[1,"qwentwo",0],[1,"qwen",0.75]]);
  assert.deepEqual(unpackPair(second, [1], "qwen").map(r => [r.text, r.arm, r.samples[0]]), [[1,"qwen",0.75]]);
  assert.throws(() => unpackPair(pair, [1], "qwen"));
  assert.throws(() => unpackPair(wave, [1], "other"));
  assert.throws(() => unpackPair(wave, [1]));
  assert.throws(() => unpackPair(Buffer.concat([pair, Buffer.alloc(1)]), [1]));
  pair.writeFloatLE(NaN, 8);
  assert.throws(() => unpackPair(pair, [1]));
});
