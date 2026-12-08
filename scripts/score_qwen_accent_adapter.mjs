// Score the fixed local Qwen adapter trial using independent models and synthetic inputs.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {open} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {alignedWords, summarizeRanks} from "./benchmark_voice_browser_trial.mjs";
import {evaluationModels, syntheticSpeakerMatrix} from "./benchmark_voice_enrollment.mjs";
import {describe, distances, resample} from "./benchmark_voice_lab.mjs";
import {decodeWhisperClips, normalizeWhisperWords} from "./benchmark_voice_whisper.mjs";
import {decodeTrialWave} from "./render_voice_accent_transfer.mjs";

const arms = ["reference", "base-two", "base-six", "adapt-two", "adapt-six"];
const speakers = ["kokoro", "kitten"];
const sentences = [
  {text:"Please leave my glasses near the door.", meaning:["glasses", "door"]},
  {text:"Do not put the warm towel on the chair.", meaning:["not", "warm", "towel", "chair"], negation:"not"},
];
const caseCount = speakers.length * sentences.length * arms.length;
const maxWaveBytes = 44 + 24000 * 2 * 15;
const acousticFields = ["envelopeDb", "pitchSemitones", "contourSemitones", "durationMs"];
const clipName = (speaker, arm, index) => [speaker, arm, index].join("-") + ".wav";
const mean = values => values.length ? values.reduce((sum, n) => sum + n, 0) / values.length : null;
const sum = (rows, field) => rows.reduce((total, row) => total + row[field], 0);

export function adapterTrial(args) {
  if (!args.length) return "weight-adapter-v1";
  const trials = {"--decoder":"decoder-adapter-v1", "--anchor":"anchor-adapter-v1"};
  assert.ok(args.length === 1 && Object.hasOwn(trials, args[0]),
    "Expected the fixed synthetic adapter trial, --decoder or --anchor");
  return trials[args[0]];
}

export function validateAdapterOutputs(manifest) {
  assert.ok(manifest?.version === 1 && manifest.syntheticOnly === true, "Expected the sealed synthetic adapter trial");
  assert.ok(Array.isArray(manifest.clips) && manifest.clips.length === caseCount, "Incomplete adapter clip inventory");
  const clips = new Map();
  for (const clip of manifest.clips) {
    assert.ok(speakers.includes(clip?.speaker) && arms.includes(clip?.arm) &&
      Number.isInteger(clip?.index) && sentences[clip.index], "Unexpected adapter trial case");
    const {speaker, arm, index, text, file, sha256} = clip;
    assert.ok(text === sentences[index].text && file === clipName(speaker, arm, index),
      "Unexpected adapter clip sentence or filename");
    assert.ok(typeof sha256 === "string" && /^[a-f0-9]{64}$/u.test(sha256), "Missing adapter clip hash");
    assert.ok(!clips.has(file), "Duplicate adapter clip");
    clips.set(file, {speaker, arm, index, text, file, sha256});
  }
  // The ranking helper expects the four references first.
  const ordered = [];
  for (const arm of arms) for (const speaker of speakers) for (const index of sentences.keys()) {
    ordered.push(clips.get(clipName(speaker, arm, index)));
  }
  return ordered;
}

export function validateAnchorAliases(records) {
  const byFile = new Map(records.map(record => [record.file, record.sha256]));
  for (const speaker of speakers) for (const index of sentences.keys()) {
    const baseline = byFile.get(clipName(speaker, "base-two", index));
    assert.ok(baseline && byFile.get(clipName(speaker, "base-six", index)) === baseline,
      "Anchor base aliases must match for " + speaker + " sentence " + (index + 1));
  }
}

async function loadWave(dir, clip) {
  const file = await open(path.join(dir, clip.file), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  let bytes;
  try {
    const stats = await file.stat();
    assert.ok(stats.isFile() && stats.size >= 44 && stats.size <= maxWaveBytes, "Invalid adapter WAV size");
    bytes = Buffer.alloc(stats.size + 1);
    let total = 0;
    while (total < bytes.length) {
      const {bytesRead} = await file.read(bytes, total, bytes.length - total, total);
      if (!bytesRead) break;
      total += bytesRead;
    }
    assert.equal(total, stats.size, "Adapter WAV size changed during read");
    const body = bytes.subarray(0, total);
    assert.equal(createHash("sha256").update(body).digest("hex"), clip.sha256, "Adapter WAV hash mismatch");
    return resample(decodeTrialWave(body, 15));
  } finally {
    bytes?.fill(0);
    await file.close();
  }
}

export function adapterRankRows(clips, matrix) {
  assert.equal(clips.length, caseCount);
  assert.ok(matrix.length === caseCount && matrix.every(row => row.length === caseCount && row.every(Number.isFinite)),
    "Invalid speaker score matrix");
  const refCount = speakers.length * sentences.length;
  assert.ok(clips.slice(0, refCount).every(clip => clip.arm === "reference") &&
    clips.slice(refCount).every(clip => clip.arm !== "reference"), "Adapter rank inputs must put references first");
  const mapped = clips.map(clip => ({speaker:speakers.indexOf(clip.speaker), text:clip.index}));
  const scores = summarizeRanks(mapped.slice(0, refCount), mapped.slice(refCount), matrix, speakers.length, sentences.length);
  const crossText = [...scores.referenceCases, ...scores.cases.map(row => row.crossText)];
  return crossText.map((row, i) => ({rank:row.rank, margin:row.margin, targetCosine:row.matched,
    otherCosine:row.wrong[0], otherSpeaker:speakers.find(speaker => speaker !== clips[i].speaker),
    referenceSentence:sentences[1 - clips[i].index].text}));
}

function compareAcoustics(description, reference) {
  if (!description || !reference) return {status:"unavailable", reason:"No active speech frames."};
  return {status:"scored", ...distances(reference, description)};
}

function acousticDescription(pcm) {
  try { return describe(pcm); }
  catch (error) {
    if (error.code === "ERR_ASSERTION" && error.message === "No speech frames in held-out output") return null;
    throw error;
  }
}

function summarize(rows) {
  const speech = rows.map(row => row.whisper);
  const measured = rows.map(row => row.sameTextAcoustics).filter(row => row?.status === "scored");
  const acoustics = Object.fromEntries(acousticFields.map(field => {
    const values = measured.map(row => row[field]).filter(Number.isFinite);
    return [field, {cases:values.length, mean:mean(values)}];
  }));
  return {clips:rows.length, words:sum(speech, "words"), wordErrors:sum(speech, "errors"),
    exactClips:speech.filter(row => row.errors === 0).length,
    substitutions:sum(speech, "substitutions"), deletions:sum(speech, "deletions"), insertions:sum(speech, "insertions"),
    lostNegations:speech.filter(row => row.lostNegation).length,
    crossTextFirst:rows.filter(row => row.crossTextSpeaker.rank === 1).length,
    meanTargetCosine:mean(rows.map(row => row.crossTextSpeaker.targetCosine)),
    meanMargin:mean(rows.map(row => row.crossTextSpeaker.margin)), sameTextAcoustics:acoustics};
}

function pairedDeltas(rows, size) {
  const byFile = new Map(rows.map(row => [row.file, row]));
  return rows.filter(row => row.arm === "adapt-" + size).map(after => {
    const before = byFile.get(clipName(after.speaker, "base-" + size, after.index));
    const acousticDeltas = acousticFields.map(field => {
      const a = after.sameTextAcoustics[field], b = before.sameTextAcoustics[field];
      return [field, Number.isFinite(a) && Number.isFinite(b) ? a - b : null];
    });
    return {speaker:after.speaker, index:after.index, identicalWav:after.sha256 === before.sha256,
      wordErrors:after.whisper.errors - before.whisper.errors,
      rankBefore:before.crossTextSpeaker.rank, rankAfter:after.crossTextSpeaker.rank,
      margin:after.crossTextSpeaker.margin - before.crossTextSpeaker.margin,
      targetCosine:after.crossTextSpeaker.targetCosine - before.crossTextSpeaker.targetCosine,
      sameTextAcoustics:Object.fromEntries(acousticDeltas)};
  });
}

export function buildAdapterResults(clips, transcripts, matrix) {
  assert.ok(transcripts.length === clips.length && transcripts.every(text => typeof text === "string"),
    "Missing or invalid Whisper transcripts");
  const speakerRows = adapterRankRows(clips, matrix);
  const features = new Map(clips.map(clip => [clip.file, acousticDescription(clip.pcm)]));
  const rows = clips.map(({pcm, ...clip}, i) => {
    const expected = sentences[clip.index];
    const raw = transcripts[i];
    const reference = clipName(clip.speaker, "reference", clip.index);
    return {...clip, durationSeconds:pcm.length / 16000,
      whisper:{raw, ...alignedWords(expected.text, normalizeWhisperWords(raw), expected.meaning, expected.negation)},
      crossTextSpeaker:speakerRows[i],
      sameTextAcoustics:clip.arm === "reference" ? null : compareAcoustics(features.get(clip.file), features.get(reference))};
  });
  return {rows, byArm:Object.fromEntries(arms.map(arm => [arm, summarize(rows.filter(row => row.arm === arm))])),
    paired:{two:pairedDeltas(rows, "two"), six:pairedDeltas(rows, "six")}};
}

async function main() {
  const trial = adapterTrial(process.argv.slice(2));
  const dir = await checkedDir(path.join(root, ".care4/voice-evaluation", trial));
  const records = validateAdapterOutputs(await readJson(dir, "outputs.json"));
  const anchored = trial === "anchor-adapter-v1";
  if (anchored) validateAnchorAliases(records);
  const clips = [];
  try {
    for (const record of records) clips.push({...record, pcm:await loadWave(dir, record)});
    const whisper = await decodeWhisperClips(clips);
    const matrix = await syntheticSpeakerMatrix(clips);
    const result = buildAdapterResults(clips, whisper.transcripts, matrix);
    const report = {version:1, syntheticOnly:true, trial, sources:speakers, sentences,
      model:{words:{name:"OpenAI Whisper tiny.en", runtime:whisper.runtime, torch:whisper.torch},
        speaker:evaluationModels.speakerVerification},
      method:{words:"Each full clip receives an independent English machine transcript.",
        speaker:"The other sentence supplies one reference per synthetic speaker. Ties count against the target.",
        acoustics:"Whole-clip envelope, pitch, pitch contour and length compare to the same speaker on the same script.",
        deltas:anchored ? "Paired differences subtract the shared two-vector base. Base-six is an identical alias. Two and six refer to the readings used to fit both weight changes." :
          "Paired differences subtract the base result from the adapted result at the same enrollment size."},
      ...result};
    process.stdout.write(JSON.stringify(report, null, 2) + "\n");
  } finally { for (const clip of clips) clip.pcm.fill(0); }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => {
    process.stderr.write("Synthetic adapter evaluation failed. " + error.message + "\n");
    process.exitCode = 1;
  });
}
