import assert from "node:assert/strict";
import test from "node:test";
import {compareArms, completeCases, rankScoreList, selectBoundedRetries, selectRetry} from "../../scripts/benchmark_qwen_word_repair_evaluation.mjs";
import {alignedWords} from "../../scripts/benchmark_voice_browser_trial.mjs";

const expected = "Do not open that blue door.";
const align = heard => alignedWords(expected, heard, ["not", "open", "blue", "door"], "not");
const exact = align(expected);

function rows() {
  return Array.from({length: 16}, (_, i) => {
    const speaker = Math.floor(i / 4), text = i % 4;
    const rank = length => rankScoreList(speaker, Array.from({length}, (_, j) => j === speaker ? 0.75 : 0.5));
    const four = rank(4), nine = rank(9);
    return {speaker, text, pcm16kSha256: `original-${i}`, wav2vec: exact, whisper: exact,
      acoustic: {envelopeDb: 4, pitchSemitones: 1, contourSemitones: 1, durationMs: 200},
      fourCandidate: {sameText: four, crossText: four}, nineCandidate: {sameText: nine, crossText: nine}};
  });
}

test("a tied candidate beats first-place eligibility in both candidate sets", () => {
  const ranking = rankScoreList(2, [0.4, 0.5, 0.5, 0.2]);
  assert.deepEqual(ranking, {rank: 2, matched: 0.5, nearest: 1, margin: 0, scores: [0.4, 0.5, 0.5, 0.2]});
  assert.throws(() => rankScoreList(0, [1, NaN]));
});

test("the paired audit accepts reordered cases and rejects duplicate cases", () => {
  const input = rows();
  assert.deepEqual(completeCases(input.slice().reverse()), input);
  assert.throws(() => completeCases([input[1], ...input.slice(1)]), /Sentence mismatch/u);
  assert.throws(() => compareArms(input, input.slice(1)));
});

test("the paired audit reports nine-candidate gains separately and fails on independent word loss", () => {
  const before = rows(), after = rows();
  before[0].nineCandidate.crossText = rankScoreList(0, [0.5, 0.6, 0.1, 0.3, 0.2, 0.2, 0.3, 0.3, 0.1]);
  after[0].pcm16kSha256 = "alternate";
  const win = compareArms(before, after);
  assert.equal(win.matchedCases, 16);
  assert.equal(win.changedWaveforms, 1);
  assert.equal(win.fourCandidate.strictWin.accepted, false);
  assert.equal(win.nineCandidate.gainedFirst, 1);
  assert.equal(win.nineCandidate.lostFirst, 0);
  assert.equal(win.nineCandidate.strictWin.accepted, true);
  after[0].whisper = align("Do open that blue door.");
  const loss = compareArms(before, after);
  assert.equal(loss.nineCandidate.strictWin.criteria.whisperDeletions, false);
  assert.equal(loss.nineCandidate.strictWin.criteria.whisperNegation, false);
  assert.equal(loss.nineCandidate.strictWin.accepted, false);
  assert.equal(loss.rows[0].whisper.newlyLostNegation, true);
  assert.deepEqual(loss.rows[0].whisper.newWordEdits, [{type: "D", at: 1, expected: "not"}]);
});

test("a word repair must reduce edits without losing a target position or changing polarity", () => {
  const first = align("Do not close the red door.");
  assert.equal(selectRetry(exact, first).reason, "exact-original");
  assert.equal(selectRetry(first, null).reason, "no-usable-retry-transcript");
  assert.equal(selectRetry(first, first).reason, "retry-has-no-fewer-errors");
  assert.equal(selectRetry(first, align("Do not open that door.")).reason, "retry-adds-deletion");
  assert.equal(selectRetry(first, align("Do now open that blue door.")).reason, "retry-loses-negation");
  assert.equal(selectRetry(first, align("Do not open that blue door no.")).reason, "retry-adds-polarity-edit");
  assert.deepEqual(selectRetry(first, exact), {selected: "alternate", reason: "fewer-word-errors"});
});

test("bounded retries keep the earliest eligible minimum and stop considering later results after an exact choice", () => {
  const first = align("Do not close the red door.");
  const better = align("Do not open that red door.");
  const equal = align("Do not open the blue door.");
  const betterWithMissingWord = align("Do not open that door.");
  assert.deepEqual(selectBoundedRetries(first, [better, equal, betterWithMissingWord]), {
    selectedIndex: 0, reasons: ["fewer-word-errors", "no-better-than-earlier-candidate", "retry-adds-deletion"],
  });
  assert.deepEqual(selectBoundedRetries(first, [null, exact, equal]), {
    selectedIndex: 1, reasons: ["no-usable-retry-transcript", "fewer-word-errors", "unused-after-exact"],
  });
});
