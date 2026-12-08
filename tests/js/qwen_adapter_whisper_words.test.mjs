import assert from "node:assert/strict";
import test from "node:test";
import {commonCases, selectWhisperWindows} from "../../scripts/measure_qwen_adapter_whisper_words.mjs";

const text = "Do not put the warm towel on the chair.";
const targets = ["warm", "chair"];
const align = () => text.split(" ").map((word, i) => ({word, start:i / 4, end:(i + 1) / 4, probability:0.99}));
const windows = (transcript, words, seconds = 3) => selectWhisperWindows(text, targets, transcript, words, seconds);

test("native alignment keeps each target in script order, including non-target repeated words", () => {
  const words = align();
  words[4].probability = 0.70;
  assert.deepEqual([...windows(text.toUpperCase(), words)], [
    ["warm", {timestamp:{start:1, end:1.25, probability:0.70}}],
    ["chair", {timestamp:{start:2, end:2.25, probability:0.99}}],
  ]);
  assert.equal(windows(text.replace("not ", ""), words).get("warm").reason, "script-not-confirmed");
  words[8].word = "warm";
  assert.equal(windows(text, words).get("warm").reason, "timestamp-words-not-confirmed");
});

test("an out-of-range or low-confidence target abstains and overlap rejects the clip", () => {
  const words = align();
  words[4].probability = 0.6999;
  assert.equal(windows(text, words).get("warm").reason, "word-confidence-below-threshold-or-invalid");
  assert.equal(windows(text, words, 2.18).get("chair").reason, "word-duration-or-bounds");
  words[8].end = 4.01;
  assert.equal(windows(text, words, 5).get("chair").reason, "word-duration-or-bounds");
  words[8].end = words[8].start;
  assert.equal(windows(text, words).get("chair").reason, "word-duration-or-bounds");
  words[3].start = 0.73;
  assert.equal(windows(text, words).get("warm").reason, "non-monotonic-timestamps");
});

test("paired averages use only jointly measured words", () => {
  const sample = (word, arm, targetDistance) => ({speaker:"kitten", index:1, word, arm, status:"measured",
    targetDistance, otherDistance:1, margin:1 - targetDistance});
  const rows = [sample("chair", "before", 0.5), sample("warm", "before", 0.9), sample("chair", "after", 0.25)];
  const paired = commonCases(rows, "before", "after");
  assert.deepEqual(paired.words, [{speaker:"kitten", index:1, word:"chair"}]);
  assert.deepEqual(paired.targetDistance, {before:0.5, after:0.25, change:-0.25});
  assert.equal(paired.beforeOnly, 1);
  assert.equal(paired.afterOnly, 0);
  assert.equal(commonCases(rows, "before", "absent").targetDistance.before, null);
});
