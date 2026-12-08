import assert from "node:assert/strict";
import test from "node:test";
import {comparePairLabels, resampleTrialWave, validateTransferBatch} from "../../scripts/benchmark_voice_accent_transfer.mjs";
import {encodeTrialWave} from "../../scripts/render_voice_accent_transfer.mjs";

const source = "indian";
const arm = "openvoice-two";
const clips = [
  {index:0, text:"Do not open that blue door.", file:"indian-openvoice-two-0.wav", sha256:"a".repeat(64)},
  {index:1, text:"Please bring the warm water.", file:"indian-openvoice-two-1.wav", sha256:"b".repeat(64)},
];
const batch = {source, arm, status:"rendered", clips, failures:[]};

test("a trial result binds the written held-out sentence to its indexed audio", () => {
  assert.deepEqual(validateTransferBatch(batch, source, arm).clips.map(row => row.file), clips.map(row => row.file));
  assert.throws(() => validateTransferBatch({...batch, clips:[clips[0], clips[0]]}, source, arm), /Duplicate/);
  assert.throws(() => validateTransferBatch({...batch, clips:[{...clips[0], index:"0"}, clips[1]]}, source, arm), /sentence/);
  assert.throws(() => validateTransferBatch({...batch, clips:[{...clips[0], text:clips[1].text}, clips[1]]}, source, arm), /sentence/);
  assert.throws(() => validateTransferBatch({...batch, clips:[{...clips[0], file:"../audio.wav"}, clips[1]]}, source, arm), /filename/);
  assert.throws(() => validateTransferBatch({...batch, clips:[{...clips[0], sha256:"invalid"}, clips[1]]}, source, arm), /hash/);
});

test("failed and incomplete fits preserve their actual status and clip count", () => {
  assert.throws(() => validateTransferBatch({...batch, clips:[clips[0]]}, source, arm), /clip count/);
  assert.deepEqual(validateTransferBatch({...batch, status:"partial", clips:[clips[1]],
    failures:[{index:0, stage:"render", code:"synthesis_failed"}]}, source, arm),
  {source, arm, status:"partial", clips:[{index:1, file:clips[1].file, sha256:clips[1].sha256}],
    failures:[{index:0, stage:"render", code:"synthesis_failed"}]});
  assert.equal(validateTransferBatch({...batch, status:"fit-rejected", clips:[]}, source, arm).status, "fit-rejected");
  assert.throws(() => validateTransferBatch({...batch, status:"invented", clips:[]}, source, arm), /clip count/);
});

test("pair comparison respects uncertainty from either side", () => {
  const india = {status:"match", label:"India"};
  const england = {status:"match", label:"England"};
  assert.equal(comparePairLabels(england, england), "same-reference-group");
  assert.equal(comparePairLabels(india, england), "different-reference-group");
  assert.equal(comparePairLabels({status:"uncertain"}, india), "unresolved");
  assert.equal(comparePairLabels(india, {status:"not-scored"}), "unresolved");
});

test("the evaluator resamples an entire valid 24 kHz clip and rejects damaged headers", () => {
  const samples = Float32Array.from({length:6000}, (_, i) => Math.sin(i / 8) / 2);
  const wav = encodeTrialWave({sampleRate:24000, samples});
  const decoded = resampleTrialWave(wav);
  assert.equal(decoded.length, 4000);
  assert.ok(decoded.some(x => Math.abs(x) > 0.05));
  assert.throws(() => resampleTrialWave(wav.subarray(0, -1)));
  wav.writeUInt32LE(16000, 24);
  assert.throws(() => resampleTrialWave(wav));
});
