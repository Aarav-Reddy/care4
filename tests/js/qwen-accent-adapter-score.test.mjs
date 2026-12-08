import assert from "node:assert/strict";
import test from "node:test";
import {adapterRankRows, adapterTrial, buildAdapterResults, validateAdapterOutputs, validateAnchorAliases} from "../../scripts/score_qwen_accent_adapter.mjs";

const sentences = ["Please leave my glasses near the door.", "Do not put the warm towel on the chair."];
const speakers = ["kokoro", "kitten"];
const arms = ["reference", "base-two", "base-six", "adapt-two", "adapt-six"];
const records = arms.flatMap(arm => speakers.flatMap(speaker => sentences.map((text, index) =>
  ({speaker, arm, index, text, file:[speaker, arm, index].join("-") + ".wav", sha256:"a".repeat(64)}))));
const manifest = {version:1, syntheticOnly:true, clips:records};
const matrix = () => records.map((_, row) => records.map((__, col) => row === col ? 1 : 0.4));

test("the CLI accepts only the default and the fixed decoder and anchor trials", () => {
  assert.equal(adapterTrial([]), "weight-adapter-v1");
  assert.equal(adapterTrial(["--decoder"]), "decoder-adapter-v1");
  assert.equal(adapterTrial(["--anchor"]), "anchor-adapter-v1");
  assert.throws(() => adapterTrial(["../recording"]), /fixed synthetic adapter trial/);
  assert.throws(() => adapterTrial(["--decoder", "../recording"]), /fixed synthetic adapter trial/);
});

test("the shared anchor report rejects any base-six clip that differs from its base-two alias", () => {
  assert.doesNotThrow(() => validateAnchorAliases(validateAdapterOutputs(manifest)));
  const changed = records.map(row => row.file === "kitten-base-six-1.wav" ? {...row, sha256:"b".repeat(64)} : row);
  assert.throws(() => validateAnchorAliases(validateAdapterOutputs({...manifest, clips:changed})), /base aliases must match for kitten/);
});

test("the adapter manifest allows only the complete sealed synthetic panel", () => {
  assert.deepEqual(validateAdapterOutputs({...manifest, clips:[...records].reverse()}), records);
  assert.throws(() => validateAdapterOutputs({...manifest, syntheticOnly:false}), /synthetic/);
  assert.throws(() => validateAdapterOutputs({...manifest, clips:records.slice(1)}), /inventory/);
  assert.throws(() => validateAdapterOutputs({...manifest, clips:[records[1], ...records.slice(1)]}), /Duplicate/);
  for (const [change, error] of [
    [{file:"../some-recording.wav"}, /filename/],
    [{text:sentences[1]}, /sentence/],
    [{index:"0"}, /trial case/],
    [{sha256:"a".repeat(12)}, /hash/],
  ]) {
    assert.throws(() => validateAdapterOutputs({...manifest, clips:[{...records[0], ...change}, ...records.slice(1)]}), error);
  }
});

test("speaker ranks exclude the spoken sentence and ties count against the target", () => {
  const scores = matrix();
  const trial = records.findIndex(row => row.file === "kokoro-adapt-two-0.wav");
  scores[trial][0] = 0.99;
  scores[trial][1] = 0.2;
  scores[trial][2] = 0.01;
  scores[trial][3] = 0.8;
  const ranks = adapterRankRows(records, scores);
  assert.equal(ranks[trial].rank, 2);
  assert.equal(ranks[trial].targetCosine, 0.2);
  assert.equal(ranks[trial].otherCosine, 0.8);
  assert.equal(ranks[trial].referenceSentence, sentences[1]);
  assert.equal(ranks[0].rank, 2);
  assert.equal(ranks[0].margin, 0);
  scores[trial][1] = Number.NaN;
  assert.throws(() => adapterRankRows(records, scores), /Invalid speaker score/);
});

test("paired deltas retain negation loss and compare the matching source and enrollment size", () => {
  const clips = records.map((record, i) => ({...record, sha256:i.toString(16).padStart(64, "0"),
    pcm:Float32Array.from({length:record.arm === "adapt-six" ? 12000 : 8000},
      (_, j) => 0.3 * Math.sin(2 * Math.PI * j / 80))}));
  const transcripts = clips.map(row => row.file === "kitten-adapt-six-1.wav" ?
    "Do put the warm towel on the chair." : row.text);
  const report = buildAdapterResults(clips, transcripts, matrix());
  assert.equal(report.byArm["base-six"].wordErrors, 0);
  assert.equal(report.byArm["adapt-six"].wordErrors, 1);
  assert.equal(report.byArm["adapt-six"].lostNegations, 1);
  assert.equal(report.byArm["adapt-six"].crossTextFirst, 0);
  assert.equal(report.byArm.reference.sameTextAcoustics.durationMs.cases, 0);
  const pairedRow = report.paired.six.find(row => row.speaker === "kitten" && row.index === 1);
  assert.equal(pairedRow.wordErrors, 1);
  assert.equal(pairedRow.identicalWav, false);
  assert.equal(pairedRow.sameTextAcoustics.durationMs, 250);
  assert.equal(report.paired.two.find(row => row.speaker === "kitten" && row.index === 1).wordErrors, 0);
});
