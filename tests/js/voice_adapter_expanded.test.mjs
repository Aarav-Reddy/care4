import assert from "node:assert/strict";
import test from "node:test";
import {rankAcrossSentences, validateDistractors} from "../../scripts/score_voice_adapter_expanded.mjs";

const presets = ["expr-voice-2-m", "expr-voice-2-f", "expr-voice-3-m", "expr-voice-4-m", "expr-voice-4-f", "expr-voice-5-m", "expr-voice-5-f"];
const texts = ["Please leave my glasses near the door.", "Do not put the warm towel on the chair."];
const reference = (speaker, index) => ({speaker, index, text:texts[index], file:`${speaker}-reference-${index}.wav`, sha256:"a".repeat(64)});
const fullSet = speakers => speakers.flatMap(speaker => [reference(speaker, 0), reference(speaker, 1)]);

test("the shared reference manifest requires both same-script WAVs from all seven fixed distractors", () => {
  const clips = fullSet(presets);
  const manifest = rows => ({version:1, syntheticOnly:true, clips:rows});
  assert.deepEqual(validateDistractors(manifest(clips.toReversed())).map(row => row.file), clips.map(row => row.file));
  assert.throws(() => validateDistractors(manifest(clips.slice(1))));
  assert.throws(() => validateDistractors(manifest([clips[1], ...clips.slice(1)])));
  assert.throws(() => validateDistractors(manifest([{...clips[0], file:"../voice.wav"}, ...clips.slice(1)])));
  assert.throws(() => validateDistractors(manifest([{...clips[0], speaker:"expr-voice-3-f"}, ...clips.slice(1)])));
});

test("cross-sentence rank ignores same-text scores and counts every tie against the target", () => {
  const references = fullSet(["kokoro", "kitten", ...presets]);
  const scores = [0, 0.7, 0.99, 0.7, 0.92, 0.4, 0.6, 0.7, 0.8, 0.4, 0.8, 0.4, 0.7, 0.1, 0.2, 0.4, 1, 0.5];
  const tied = rankAcrossSentences(reference("kokoro", 0), references, scores);
  assert.equal(tied.rank, 3);
  assert.equal(tied.referenceText, texts[1]);
  assert.equal(tied.closestWrong, 0.7);
  assert.equal(tied.matched, 0.7);
  assert.equal(tied.margin, 0);
  assert.equal(tied.targetTies, 2);
  assert.deepEqual(tied.closestWrongSpeakers, ["kitten", "expr-voice-2-f"]);
  assert.equal(tied.scores.length, 9);
  assert.equal(rankAcrossSentences(reference("kokoro", 1), references, scores).rank, 9);
  scores[1] = 0.8;
  assert.equal(rankAcrossSentences(reference("kokoro", 0), references, scores).rank, 1);
});
