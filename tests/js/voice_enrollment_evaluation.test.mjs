import assert from "node:assert/strict";
import test from "node:test";
import {capturePublicFixture} from "../../scripts/benchmark_voice_capture.mjs";
import {packMetricInputs, scoreSimilarities} from "../../scripts/benchmark_voice_enrollment.mjs";

test("the enrollment worklet emits 16 kHz mono without renormalizing the source", () => {
  const audio = {sampleRate:24000, samples:new Float32Array(24000).fill(0.25)};
  for (const rate of [44100, 48000]) {
    const output = capturePublicFixture(audio, rate);
    assert.equal(output.length, 16000);
    assert.ok(output.every(sample => sample === 0.25));
    assert.equal(capturePublicFixture(audio, rate, 2)[8000], 0.5);
  }
  // A 48 kHz input alternates sign. Each worklet output averages three native samples.
  const samples = Float32Array.from({length:480}, (_, i) => i % 2 ? -0.75 : 0.75);
  const captured = capturePublicFixture({sampleRate:48000, samples}, 48000);
  assert.deepEqual(Array.from(captured.slice(0,4)), [0.25, -0.25, 0.25, -0.25]);
});

test("the independent scorer receives only length-prefixed finite 16 kHz samples", () => {
  const pcm = new Float32Array(16000);
  pcm[0] = -0.3;
  const buffer = packMetricInputs([{pcm}, {pcm:pcm.subarray(0,8000)}]);
  assert.equal(buffer.readUInt32LE(0),2);
  assert.equal(buffer.readUInt32LE(4),16000);
  assert.equal(buffer.readFloatLE(8),pcm[0]);
  assert.equal(buffer.readUInt32LE(64008),8000);
  assert.equal(buffer.length,96012);
  assert.throws(() => packMetricInputs([]));
  assert.throws(() => packMetricInputs([{pcm:pcm.subarray(0,1000)}]));
  pcm[20] = NaN;
  assert.throws(() => packMetricInputs([{pcm}]));
});

test("speaker rankings hold text constant and count refusal of an enrollment", () => {
  const keys = [], labels = [];
  function add(kind, voice, text, effective) { keys.push([kind,voice,text].join("/")); labels.push(effective); }
  for (let text = 0; text < 4; text++) add("stock",-1,text,7);
  for (let voice = 0; voice < 3; voice++) for (let text = 0; text < 4; text++) {
    add("reference",voice,text,voice);
    add("two",voice,text,(voice+1)%3);
    if (voice !== 2) add("six",voice,text,voice);
  }
  const scores = labels.map(a => labels.map(b => Number(a === b)));
  const result = scoreSimilarities(keys,scores);
  assert.equal(result.referenceControl.correct,36);
  assert.equal(result.referenceControl.trials,36);
  assert.equal(result.summary.two.rankedFirst,0);
  assert.equal(result.summary.two.threeWayComparisons,12);
  assert.equal(result.summary.two.pairComparisons,24);
  assert.equal(result.summary.six.completed,8);
  assert.equal(result.summary.six.planned,12);
  assert.equal(result.summary.six.rankedFirst,0);
  assert.equal(result.summary.six.threeWayComparisons,0);
  assert.equal(result.summary.six.matchedBeatsWrong,8);
  assert.deepEqual(result.pairedChangeFromTwoToSix,{clips:8,improved:8,meanCosineGain:1});
  assert.equal(result.crossText.summary.two.rankedFirst,0);
  assert.equal(result.crossText.summary.six.rankedFirst,8);
  assert.equal(result.crossText.summary.six.meanMargin,1);
  assert.deepEqual(result.crossText.pairedChangeFromTwoToSix,{trials:8,improvedMargin:8,meanMarginGain:2});
});

test("identical text cannot count toward cross-text clone retrieval", () => {
  const keys = [], textIds = [];
  for (let speaker = 0; speaker < 3; speaker++) for (let text = 0; text < 4; text++) {
    for (const kind of ["reference","two","six"]) { keys.push([kind,speaker,text].join("/")); textIds.push(text); }
  }
  const scores = textIds.map(i => textIds.map(j => Number(i===j)));
  const out = scoreSimilarities(keys,scores);
  assert.equal(out.summary.six.meanMatched,1);
  assert.equal(out.crossText.summary.six.meanMatched,0);
  assert.equal(out.crossText.summary.six.rankedFirst,0);
  assert.equal(out.crossText.summary.six.trials,12);
});
