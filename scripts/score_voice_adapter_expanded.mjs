// Secondary offline ECAPA panel shared by both fixed synthetic adapter trials.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {mkdir} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {createHeldOutKittenFixture} from "./benchmark_voice_accent.mjs";
import {checkedDir, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {evaluationModels, syntheticSpeakerMatrix} from "./benchmark_voice_enrollment.mjs";
import {resample} from "./benchmark_voice_lab.mjs";
import {trialName} from "./measure_qwen_adapter_words.mjs";
import {encodeTrialWave, readWave, writeTrialFile} from "./render_voice_accent_transfer.mjs";
import {validateAdapterOutputs} from "./score_qwen_accent_adapter.mjs";
import {basePracticePhones} from "./voice_lab_text.mjs";

const parent = path.join(root, ".care4/voice-evaluation");
const panel = path.join(parent, "weight-adapter-expanded-v1");
const weightTrial = "weight-adapter-v1";
const targetManifestSha256 = "473a48ae8c89124f4e09029d2a1b528c4113c62a8a580792539a248a07a14bf0";
const distractorManifestSha256 = "48c07a6d97934c6876edba1afa1a9c1f8974de1fe3b985b683660d389f876736";
const distractors = ["expr-voice-2-m", "expr-voice-2-f", "expr-voice-3-m", "expr-voice-4-m", "expr-voice-4-f", "expr-voice-5-m", "expr-voice-5-f"];
const speakers = ["kokoro", "kitten", ...distractors];
const arms = ["base-two", "base-six", "adapt-two", "adapt-six"];
const sentences = ["Please leave my glasses near the door.", "Do not put the warm towel on the chair."];
const hash = bytes => createHash("sha256").update(bytes).digest("hex");
const fileName = (speaker, index) => `${speaker}-reference-${index}.wav`;
const rowKey = (speaker, index) => `${speaker}/${index}`;

export function validateDistractors(manifest) {
  assert.ok(manifest?.version === 1 && manifest.syntheticOnly === true && Array.isArray(manifest.clips) &&
    manifest.clips.length === distractors.length * sentences.length, "Incomplete distractor panel");
  const byKey = new Map();
  for (const clip of manifest.clips) {
    const {speaker, index, text, file, sha256} = clip;
    const key = rowKey(speaker, index);
    assert.ok(distractors.includes(speaker) && [0, 1].includes(index) && text === sentences[index] &&
      file === fileName(speaker, index) && typeof sha256 === "string" && /^[a-f0-9]{64}$/u.test(sha256) && !byKey.has(key),
      "Unexpected or duplicate distractor clip");
    byKey.set(key, {speaker, arm:"reference", index, text, file, sha256});
  }
  return distractors.flatMap(speaker => sentences.map((_, index) => byKey.get(rowKey(speaker, index))));
}

async function prepare() {
  await checkedDir(parent);
  try { await mkdir(panel, {mode:0o700}); }
  catch (error) { if (error.code !== "EEXIST") throw error; }
  await checkedDir(panel);
  let existing;
  try { existing = await readJson(panel, "distractors.json", distractorManifestSha256); }
  catch (error) { if (error.code !== "ENOENT") throw error; }
  if (existing) {
    const clips = validateDistractors(existing);
    for (const clip of clips) (await readWave(panel, clip, 15)).samples.fill(0);
    console.log("Verified the 14 frozen distractor references.");
    return;
  }
  const clips = [];
  for (const speaker of distractors) {
    const generate = await createHeldOutKittenFixture(speaker);
    try {
      for (const [index, text] of sentences.entries()) {
        const audio = await generate(text, "PLAIN.STANDARD.CLEAR", null, 0.8, basePracticePhones);
        try {
          const file = fileName(speaker, index);
          const bytes = encodeTrialWave(audio);
          await writeTrialFile(panel, file, bytes);
          clips.push({speaker, index, text, file, sha256:hash(bytes)});
        } finally { audio.samples.fill(0); }
      }
    } finally { await generate.close(); }
  }
  validateDistractors({version:1, syntheticOnly:true, clips});
  const manifest = Buffer.from(JSON.stringify({version:1, syntheticOnly:true, clips}, null, 2) + "\n");
  assert.equal(hash(manifest), distractorManifestSha256, "Distractor bytes differ from the original reference panel");
  await writeTrialFile(panel, "distractors.json", manifest);
  console.log("Prepared 14 frozen distractor references.");
}

export function rankAcrossSentences(query, references, scores) {
  assert.ok(speakers.includes(query.speaker) && [0, 1].includes(query.index), "Invalid synthetic query");
  assert.ok(references.length === 18 && scores.length === references.length && scores.every(Number.isFinite),
    "Invalid expanded comparison matrix row");
  const referenceIndex = 1 - query.index;
  const trials = references.flatMap((ref, i) => ref.index === referenceIndex ? [{speaker:ref.speaker, cosine:scores[i]}] : []);
  assert.deepEqual(trials.map(row => row.speaker), speakers, "Unexpected expanded reference order");
  const matched = trials.find(row => row.speaker === query.speaker).cosine;
  const wrong = trials.filter(row => row.speaker !== query.speaker);
  const closestWrong = Math.max(...wrong.map(row => row.cosine));
  return {rank:1 + wrong.filter(row => row.cosine >= matched).length, matched, closestWrong,
    margin:matched - closestWrong, targetTies:wrong.filter(row => row.cosine === matched).length,
    closestWrongSpeakers:wrong.filter(row => row.cosine === closestWrong).map(row => row.speaker),
    referenceIndex, referenceText:sentences[referenceIndex], scores:trials};
}

function summarize(rows) {
  const mean = key => rows.reduce((sum, row) => sum + row[key], 0) / rows.length;
  return {cases:rows.length, rank1:rows.filter(row => row.rank === 1).length,
    meanRank:mean("rank"), meanMatched:mean("matched"), meanClosestWrong:mean("closestWrong"), meanMargin:mean("margin"),
    casesWithTargetTies:rows.filter(row => row.targetTies > 0).length,
    casesWithClosestWrongTies:rows.filter(row => row.closestWrongSpeakers.length > 1).length};
}

async function score(trial) {
  const sourceDir = await checkedDir(path.join(parent, weightTrial));
  const trialDir = await checkedDir(path.join(parent, trial));
  await checkedDir(panel);
  const [canonical, frozen, output] = await Promise.all([
    readJson(sourceDir, "references.json", targetManifestSha256),
    readJson(panel, "distractors.json", distractorManifestSha256),
    readJson(trialDir, "outputs.json"),
  ]);
  const distractorRefs = validateDistractors(frozen);
  const elected = validateAdapterOutputs(output);
  const queries = elected.filter(row => row.arm !== "reference");
  const nominated = elected.filter(row => row.arm === "reference");
  assert.deepEqual(nominated, canonical.clips, "Trial targets differ from the frozen reference clips");
  const references = [...canonical.clips, ...distractorRefs];
  const referencePanelSha256 = hash(JSON.stringify(references));
  const audio = [];
  try {
    for (const ref of canonical.clips) audio.push({pcm:resample(await readWave(sourceDir, ref, 15))});
    for (const ref of distractorRefs) audio.push({pcm:resample(await readWave(panel, ref, 15))});
    for (const query of queries) audio.push({pcm:resample(await readWave(trialDir, query, 15))});
    assert.equal(audio.length, 34);
    // The pinned scorer accepts batches in multiples of four. Ignore both padding rows.
    const matrix = await syntheticSpeakerMatrix([...audio, audio[0], audio[1]]);
    const scoreRow = (clip, row) => ({...clip, ...rankAcrossSentences(clip, references, matrix[row].slice(0, references.length))});
    const controls = references.map(scoreRow);
    const rows = queries.map((clip, i) => scoreRow(clip, references.length + i));
    const role = trial === "anchor-adapter-v1" ? "Post-hoc fixed-anchor speaker ranking on the same held-out sentences." :
      "Secondary analysis on the same two held-out sentences. The primary decision rules remain in the registered protocol.";
    return {version:1, syntheticOnly:true, trial, role,
      evaluator:evaluationModels.speakerVerification,
      speakers:[{id:"kokoro", preset:"bf_isabella"}, {id:"kitten", preset:"expr-voice-3-f"},
        ...distractors.map(id => ({id, preset:id}))],
      referencePanelSha256, targetManifestSha256, distractorManifestSha256, references,
      methods:{rank:"Each query meets nine reference clips that say the other sentence. Ties count against the matched synthetic voice.",
        distractors:"Seven pinned Kitten presets read the two sentences at fixed speed 0.8 with base phones and the challenge seed role."},
      referenceControl:{all:summarize(controls), targets:summarize(controls.slice(0, nominated.length)), rows:controls},
      summary:arms.map(arm => ({arm, ...summarize(rows.filter(row => row.arm === arm))})), rows};
  } finally { for (const clip of audio) clip.pcm.fill(0); }
}

async function main() {
  const args = process.argv.slice(2);
  if (args.length === 1 && args[0] === "--prepare") return prepare();
  const result = await score(trialName(args));
  process.stdout.write(JSON.stringify(result, null, 2) + "\n");
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
