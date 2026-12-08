// Evaluate only the fixed synthetic accent trial. No paths or recordings are caller supplied.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {open} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {alignedWords, summarizeRanks} from "./benchmark_voice_browser_trial.mjs";
import {evaluationModels, syntheticSpeakerMatrix} from "./benchmark_voice_enrollment.mjs";
import {resample} from "./benchmark_voice_lab.mjs";
import {decodeWhisperClips, normalizeWhisperWords} from "./benchmark_voice_whisper.mjs";
import {decodeTrialWave} from "./render_voice_accent_transfer.mjs";
import {classifyAccentReferences} from "./voice_accent_classifier.mjs";
import smoke from "./voice_smoke_worker.js";

const sourceLabels = {indian:"India", nigerian:"Africa", "hong-kong":"Hong Kong", control:"United States"};
const arms = ["openvoice-two", "openvoice-six", "qwen-two", "qwen-six"];
const statuses = new Map([["rendered", 2], ["partial", 1], ["fit-rejected", 0], ["failed", 0], ["abstained", 0]]);
const sentences = [
  {text:"Do not open that blue door.", meaning:["not", "open", "blue", "door"], negation:"not"},
  {text:"Please bring the warm water.", meaning:["bring", "warm", "water"]},
];
const sum = (rows, field) => rows.reduce((s, row) => s + row[field], 0);
const scoreRate = 16000;
const longestRender = 30;
const maxWaveBytes = 44 + 2 * 24000 * longestRender;

function validateClip(clip, source, arm, index) {
  assert.ok(Number.isInteger(index) && sentences[index] && clip.text === sentences[index].text,
    "Unexpected held-out sentence");
  assert.ok(clip.file === [source, arm, index].join("-") + ".wav", "Unexpected synthetic clip filename");
  assert.ok(typeof clip.sha256 === "string" && /^[a-f0-9]{64}$/u.test(clip.sha256), "Missing synthetic clip hash");
  return {index, file:clip.file, sha256:clip.sha256};
}

export function validateTransferBatch(batch, source, arm) {
  assert.ok(Object.hasOwn(sourceLabels, source) && arms.includes(arm), "Unexpected trial arm");
  assert.equal(batch.source, source);
  assert.equal(batch.arm, arm);
  assert.ok(Array.isArray(batch.clips) && batch.clips.length === statuses.get(batch.status),
    "Invalid arm status or clip count");
  assert.equal(new Set(batch.clips.map(clip => clip.index)).size, batch.clips.length, "Duplicate held-out clip");
  const clips = batch.clips.map(clip => validateClip(clip, source, arm, clip.index));
  assert.ok(Array.isArray(batch.failures) && batch.failures.length <= 4, "Invalid failure list");
  const failures = batch.failures.map(({index, stage, code}) => {
    assert.ok(index === undefined || Number.isInteger(index) && sentences[index], "Invalid failed sentence index");
    assert.ok(typeof stage === "string" && /^[a-z][a-z0-9_-]{0,39}$/iu.test(stage), "Invalid failure stage");
    assert.ok(typeof code === "string" && /^[a-z][a-z0-9_-]{0,79}$/iu.test(code), "Invalid failure code");
    return {index, stage, code};
  });
  return {source, arm, status:batch.status, clips, failures};
}

function validateSources(manifest) {
  assert.equal(manifest.syntheticOnly, true);
  assert.ok(Array.isArray(manifest.sources) && [3, 4].includes(manifest.sources.length));
  const byId = new Map(manifest.sources.map(source => [source.id, source]));
  assert.equal(byId.size, manifest.sources.length);
  for (const id of byId.keys()) assert.ok(Object.hasOwn(sourceLabels, id));
  for (const id of ["indian", "nigerian", "hong-kong"]) assert.ok(byId.has(id));
  return [...byId.values()].map(({id, label, reference}) => {
    assert.ok(typeof label === "string" && /^[a-zA-Z0-9][a-zA-Z0-9 ().,-]{0,119}$/u.test(label),
      "Invalid source label");
    assert.ok(Array.isArray(reference) && reference.length === sentences.length, "Missing held-out reference");
    return {id, label, relatedModelLabel:sourceLabels[id],
      reference:reference.map((clip, i) => validateClip(clip, id, "reference", i))};
  });
}

export function resampleTrialWave(bytes) {
  return resample(decodeTrialWave(bytes, longestRender));
}

async function loadClip(dir, clip) {
  const handle = await open(path.join(dir, clip.file), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  let bytes;
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size <= maxWaveBytes, "Invalid synthetic WAV size");
    bytes = Buffer.alloc(stat.size + 1);
    let total = 0;
    while (total < bytes.length) {
      const {bytesRead} = await handle.read(bytes, total, bytes.length - total, total);
      if (bytesRead === 0) break;
      total += bytesRead;
    }
    assert.equal(total, stat.size, "Synthetic WAV size changed");
    const body = bytes.subarray(0, total);
    assert.equal(createHash("sha256").update(body).digest("hex"), clip.sha256, "Synthetic WAV hash mismatch");
    return resampleTrialWave(body);
  } finally {
    bytes?.fill(0);
    await handle.close();
  }
}

async function readWav2Vec(clips) {
  const weights = ["model-1.bin", "model-2.bin", "model-3.bin"].map(name =>
    [name, path.join(smoke.assets, "wav2vec2-base-960h", "q4-" + name)]);
  return smoke.withWorker("asr-worker.js", weights, async send => {
    const transcripts = [];
    for (const clip of clips) {
      const reply = await send({sampleRate:scoreRate, samples:clip.pcm.slice()});
      transcripts.push(typeof reply?.text === "string" ? reply.text : null);
    }
    return transcripts;
  });
}

function wordResult(index, raw, inRange, normalize = text => text) {
  const item = sentences[index];
  if (!inRange) return {status:"not-scored", reason:"The full clip exceeded the model input limit."};
  return raw === null ? {status:"unavailable"} :
    {status:"scored", raw, ...alignedWords(item.text, normalize(raw), item.meaning, item.negation)};
}

function wordSummary(clips, key) {
  const rows = clips.map(clip => clip[key]).filter(row => row.status === "scored");
  return {planned:sentences.length, scored:rows.length, exact:rows.filter(row => row.errors === 0).length,
    words:sum(rows, "words"), errors:sum(rows, "errors"), substitutions:sum(rows, "substitutions"),
    deletions:sum(rows, "deletions"), insertions:sum(rows, "insertions"),
    lostNegations:rows.filter(row => row.lostNegation).length};
}

export function comparePairLabels(source, clone) {
  if (source.status !== "match" || clone.status !== "match") return "unresolved";
  return source.label === clone.label ? "same-reference-group" : "different-reference-group";
}

async function compareAccent(rows) {
  if (rows.length !== 2) return {status:"not-scored", readings:rows.length, reason:"The fixed pair was incomplete."};
  if (rows.some(clip => clip.pcm.length > scoreRate * 6)) {
    return {status:"not-scored", readings:2, reason:"A full clip exceeded the six-second input limit."};
  }
  return classifyAccentReferences(rows.map(clip => ({samples:clip.pcm, sampleRate:scoreRate})));
}

async function variantRetrieval(references, outputs, sources) {
  if (references.some(clip => clip.pcm.length > scoreRate * 15)) return new Map();
  const eligible = outputs.filter(clip => clip.pcm.length <= scoreRate * 15);
  const clips = [...references, ...eligible];
  const inputs = [...clips];
  while (inputs.length < 16 || inputs.length % 4) inputs.push(inputs[0]);
  const matrix = await syntheticSpeakerMatrix(inputs);
  const mapped = items => items.map(clip => ({speaker:sources.findIndex(s => s.id === clip.source), text:clip.index}));
  const ranks = summarizeRanks(mapped(references), mapped(eligible), matrix, sources.length, sentences.length);
  const crossText = [...ranks.referenceCases, ...ranks.cases.map(row => row.crossText)];
  return new Map(crossText.map((rank, i) => [clips[i].file,
    {status:"scored", rank:rank.rank, targetCosine:rank.matched, margin:rank.margin}]));
}

async function captureMetric(name, evaluate) {
  try { return await evaluate(); }
  catch {
    process.stderr.write(name + " could not score the synthetic trial.\n");
    return null;
  }
}

function transcriptsByClip(clips, transcripts) {
  if (transcripts == null) return new Map();
  assert.equal(clips.length, transcripts.length, "Unexpected machine transcript count");
  return new Map(clips.map((clip, i) => [clip.file, transcripts[i]]));
}

async function loadBatches(dir, sources, sourcesOnly) {
  const batches = sources.map(source => ({source:source.id, arm:"reference", status:"rendered", clips:source.reference, failures:[]}));
  if (sourcesOnly) return batches;
  for (const {id} of sources) for (const arm of arms) {
    try {
      const batch = await readJson(dir, [id, arm].join("-") + ".json");
      batches.push(validateTransferBatch(batch, id, arm));
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      batches.push({source:id, arm, status:"not-run", clips:[], failures:[]});
    }
  }
  return batches;
}

async function scoreTrial(sourcesOnly) {
  const dir = await checkedDir(path.join(root, ".care4/voice-evaluation/accent-transfer"));
  const sources = validateSources(await readJson(dir, "source-manifest.json"));
  const batches = await loadBatches(dir, sources, sourcesOnly);
  const clips = [];
  try {
    for (const batch of batches) for (const clip of batch.clips) {
      clips.push({...clip, source:batch.source, arm:batch.arm, pcm:await loadClip(dir, clip)});
    }
    const reference = clips.filter(clip => clip.arm === "reference");
    const outputs = clips.filter(clip => clip.arm !== "reference");
    const whisperClips = clips.filter(clip => clip.pcm.length <= scoreRate * 15);
    const wav2vecClips = clips.filter(clip => clip.pcm.length <= scoreRate * 12);
    const whisper = await captureMetric("Whisper tiny.en", () => decodeWhisperClips(whisperClips));
    const wav2vec = await captureMetric("Wav2Vec2-base-960h", () => readWav2Vec(wav2vecClips));
    const ranks = await captureMetric("ECAPA speaker embeddings", () => variantRetrieval(reference, outputs, sources));
    const whisperText = transcriptsByClip(whisperClips, whisper?.transcripts);
    const wav2vecText = transcriptsByClip(wav2vecClips, wav2vec);
    const byClip = new Map(clips.map(clip => [clip.file, {index:clip.index, file:clip.file,
      sha256:clip.sha256, durationSeconds:clip.pcm.length / scoreRate, text:sentences[clip.index].text,
      whisper:wordResult(clip.index, whisperText.get(clip.file) ?? null, clip.pcm.length <= scoreRate * 15, normalizeWhisperWords),
      wav2vec:wordResult(clip.index, wav2vecText.get(clip.file) ?? null, clip.pcm.length <= scoreRate * 12),
      variantRetrieval:ranks?.get(clip.file) ?? {status:"unavailable"}}]));
    const referenceGroups = new Map();
    const results = [];
    for (const batch of batches) {
      const pair = await compareAccent(clips.filter(clip => clip.source === batch.source && clip.arm === batch.arm));
      if (batch.arm === "reference") referenceGroups.set(batch.source, pair);
      const scoredClips = batch.clips.map(clip => byClip.get(clip.file));
      results.push({...batch, clips:scoredClips, commonAccent:pair,
        sourceGroupAgreement:batch.arm === "reference" ? null : comparePairLabels(referenceGroups.get(batch.source), pair),
        whisper:wordSummary(scoredClips, "whisper"), wav2vec:wordSummary(scoredClips, "wav2vec")});
    }
    return {version:1, syntheticOnly:true, language:"English", sourcesOnly,
      sources:sources.map(({id, label, relatedModelLabel}) => ({id, label, relatedModelLabel})),
      sentences, models:{commonAccent:evaluationModels.accentProxy,
        whisper:{model:"OpenAI Whisper tiny.en", runtime:whisper?.runtime ?? null, torch:whisper?.torch ?? null},
        wav2vec:{model:"Wav2Vec2-base-960h q4"}, variantRetrieval:evaluationModels.speakerVerification},
      method:{commonAccent:"The existing two-reading agreement and abstention rules use two full clips.",
        wordErrors:"Machine transcripts use the same full clips. OpenVoice can use Wav2Vec2 when it selects a rendition.",
        variantRetrieval:"ECAPA ranks the source variants with the other sentence. All variants use the same synthetic speaker.",
        groupNames:"Model labels identify reference groups. Intended pronunciation settings supply no human accent ground truth."},
      results};
  } finally { for (const clip of clips) clip.pcm.fill(0); }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const args = process.argv.slice(2);
  assert.ok(!args.length || args.length === 1 && args[0] === "--sources-only", "Expected the fixed synthetic accent trial");
  scoreTrial(args.length === 1).then(result => process.stdout.write(JSON.stringify(result, null, 2) + "\n"))
    .catch(error => { process.stderr.write("Synthetic accent evaluation failed. " + error.message + "\n"); process.exitCode = 1; });
}
