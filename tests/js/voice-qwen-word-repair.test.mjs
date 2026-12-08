import assert from "node:assert/strict";
import {mkdtemp, readFile, rm, unlink} from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import {fileURLToPath} from "node:url";
import {saveJson, saveRendered} from "../../scripts/benchmark_voice_browser_fixtures.mjs";
import {alignedWords} from "../../scripts/benchmark_voice_browser_trial.mjs";
import {repairChoice} from "../../scripts/benchmark_qwen_word_repair.mjs";
import {rankCandidates} from "../../scripts/benchmark_qwen_bounded_repair.mjs";

test("repair keeps exact originals and accepts a strict word improvement", () => {
  const sentence = "Set a clean cup here.";
  const exact = alignedWords(sentence, "set a clean cup here");
  const first = alignedWords(sentence, "set a clean cup there");
  assert.equal(repairChoice(exact, first), "exact-original");
  assert.equal(repairChoice(first, exact), "fewer-word-errors");
  assert.equal(repairChoice(first, null), "no-usable-retry-transcript");
  assert.equal(repairChoice(first, alignedWords(sentence, "get a clean cup here")), "retry-has-no-fewer-errors");
});

test("repair rejects a different deletion despite fewer errors and the same deletion count", () => {
  const sentence = "Bring a larger cup soon.";
  const first = alignedWords(sentence, "take a cup earlier");
  const retry = alignedWords(sentence, "bring a larger cup");
  assert.equal(first.deletions, 1);
  assert.equal(retry.deletions, 1);
  assert.ok(retry.errors < first.errors);
  assert.equal(repairChoice(first, retry), "retry-adds-deletion");
  assert.equal(repairChoice(first, alignedWords(sentence, "bring a cup soon")), "fewer-word-errors");
});

test("repair rejects a new polarity edit and any lost target negation", () => {
  const positive = "Bring a larger cup soon.";
  assert.equal(repairChoice(alignedWords(positive, "take a smaller dish soon"),
    alignedWords(positive, "never bring a larger cup soon")), "retry-adds-polarity-edit");
  const negated = "Do not open that blue door.";
  const score = heard => alignedWords(negated, heard, ["not"], "not");
  const retry = score("do now open that blue door");
  assert.equal(retry.lostNegation, true);
  assert.equal(repairChoice(score("do not shut that green gate"), retry), "retry-loses-negation");
  assert.equal(repairChoice(score("do now shut that green gate"), retry), "retry-loses-negation");
});

test("a resumed save verifies prior artifacts and fills a missing file", async () => {
  const dir = await mkdtemp(fileURLToPath(new URL("./repair-test-", import.meta.url)));
  try {
    const audio = {sampleRate:24000, samples:new Float32Array(6000).fill(0.2)};
    const options = {verifyExisting:true};
    const first = await saveRendered(dir, "preference", "repairsix", 0, 3, audio);
    const high = path.join(dir, first.high.name);
    const originalBytes = await readFile(high);
    await unlink(path.join(dir, first.low.name));
    const restored = await saveRendered(dir, "preference", "repairsix", 0, 3, audio, options);
    assert.deepEqual(restored, first);
    assert.deepEqual(await readFile(high), originalBytes);
    await assert.rejects(saveRendered(dir, "preference", "repairsix", 0, 3, audio));
    audio.samples[1] = 0.8;
    await assert.rejects(saveRendered(dir, "preference", "repairsix", 0, 3, audio, options));
    assert.deepEqual(await readFile(high), originalBytes);
    await saveJson(dir, "word-repair-decisions.json", first);
    await saveJson(dir, "word-repair-decisions.json", first, options);
    await assert.rejects(saveJson(dir, "word-repair-decisions.json", {changed:true}, options));
  } finally {
    await rm(dir, {recursive:true, force:true});
  }
});

test("a bounded repair chooses the first eligible exact transcript", () => {
  const sentence = "Bring a larger cup soon.";
  const score = heard => alignedWords(sentence, heard);
  const first = score("take a smaller dish soon");
  const candidates = [
    {transcript:score("bring a larger cup")},
    {transcript:score("bring a larger cup soon")},
    {transcript:score("bring a larger cup soon")},
  ];
  assert.deepEqual(rankCandidates(first, candidates), {
    index:1, reasons:["retry-adds-deletion", "fewer-word-errors", "unused-after-exact"], errors:0,
  });
});

test("a bounded repair retains the earlier candidate on ties", () => {
  const sentence = "Bring a larger cup soon.";
  const score = heard => alignedWords(sentence, heard);
  const first = score("take a smaller dish soon");
  const candidates = [
    {transcript:score("bring a larger mug soon")},
    {transcript:score("bring a larger glass soon")},
    {transcript:null},
  ];
  assert.deepEqual(rankCandidates(first, candidates), {
    index:0, reasons:["fewer-word-errors", "no-better-than-earlier-candidate", "no-usable-retry-transcript"], errors:1,
  });
});
