// Compare local models on the fixed synthetic accent transfer trial.
import assert from "node:assert/strict";
import {createHash, randomUUID} from "node:crypto";
import {constants} from "node:fs";
import {link, open, unlink} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, enrollment, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {capturePublicFixture} from "./benchmark_voice_capture.mjs";
import {renderQwenTakes, selectContextPair} from "./benchmark_voice_qwen_trial.mjs";
import {createVoiceLabModel} from "./voice_lab_model.mjs";

const sourceIds = ["indian", "nigerian", "hong-kong", "control"];
const enrollments = Object.entries(enrollment);
const sentences = ["Do not open that blue door.", "Please bring the warm water."];
const seeds = [73000, 73001];
const clipCounts = {rendered:sentences.length, partial:1, failed:0, "fit-rejected":0};
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const sha256Pattern = /^[a-f0-9]{64}$/u;
const sampleRate = 24000;
const headerSize = 44;

export function selectSyntheticSource(manifest, sourceId) {
  assert.ok(sourceIds.includes(sourceId), "Unknown synthetic source");
  assert.ok(manifest?.version === 1 && manifest.syntheticOnly === true && Array.isArray(manifest.sources),
    "Expected a versioned synthetic source manifest");
  const ids = manifest.sources.map(source => source.id);
  assert.ok(ids.length === new Set(ids).size && ids.every(id => sourceIds.includes(id)), "Invalid source list");
  const source = manifest.sources.find(item => item.id === sourceId);
  assert.ok(source && typeof source.label === "string" && source.label.length > 0 && source.label.length <= 160,
    "Missing or invalid synthetic source");
  function validateClips(records, kind, texts) {
    assert.ok(Array.isArray(records) && records.length === texts.length, "Incomplete synthetic source");
    return texts.map((text, index) => {
      const file = `${sourceId}-${kind}-${index}.wav`;
      const record = records[index];
      assert.ok(record?.file === file && record.text === text && typeof record.sha256 === "string" &&
        sha256Pattern.test(record.sha256), "Unexpected synthetic clip name, script, or hash");
      return {file, text, sha256:record.sha256};
    });
  }
  return {id:sourceId, label:source.label, enrollment:validateClips(source.enrollment, "enroll", Object.values(enrollment)),
    reference:validateClips(source.reference, "reference", sentences)};
}

export function decodeTrialWave(bytes, maxSeconds) {
  assert.ok(bytes.length >= headerSize && bytes.toString("ascii", 0, 4) === "RIFF" &&
    bytes.toString("ascii", 8, 16) === "WAVEfmt " && bytes.toString("ascii", 36, 40) === "data" &&
    bytes.readUInt32LE(4) === bytes.length - 8 && bytes.readUInt32LE(16) === 16 &&
    bytes.readUInt16LE(20) === 1 && bytes.readUInt16LE(22) === 1 && bytes.readUInt32LE(24) === sampleRate &&
    bytes.readUInt32LE(28) === 2 * sampleRate && bytes.readUInt16LE(32) === 2 && bytes.readUInt16LE(34) === 16 &&
    bytes.readUInt32LE(40) === bytes.length - headerSize, "Expected canonical mono PCM16 WAV at 24 kHz");
  const frames = (bytes.length - headerSize) / 2;
  assert.ok(Number.isInteger(frames) && frames >= sampleRate / 4 && frames <= sampleRate * maxSeconds,
    "Synthetic clip duration is out of range");
  const samples = Float32Array.from({length:frames}, (_, index) => bytes.readInt16LE(headerSize + index * 2) / 32768);
  return {sampleRate, samples};
}

export function encodeTrialWave(audio) {
  const {samples} = audio;
  assert.ok(audio.sampleRate === sampleRate && samples instanceof Float32Array &&
    samples.length >= sampleRate / 4 && samples.length <= 30 * sampleRate &&
    samples.every(value => Number.isFinite(value) && Math.abs(value) <= 1.00001), "Invalid model output audio");
  const wav = Buffer.alloc(headerSize + 2 * samples.length);
  wav.write("RIFF", 0);
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(sampleRate, 24);
  wav.writeUInt32LE(2 * sampleRate, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(wav.length - headerSize, 40);
  for (const [index, sample] of samples.entries()) {
    wav.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(32768 * sample))), headerSize + 2 * index);
  }
  return wav;
}

async function readBounded(file, maxSize) {
  const handle = await open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await handle.stat();
    const {size} = stat;
    assert.ok(stat.isFile() && size <= maxSize, "Invalid trial file");
    const bytes = Buffer.alloc(size + 1);
    try {
      let used = 0;
      while (used < bytes.length) {
        const {bytesRead} = await handle.read(bytes, used, bytes.length - used, used);
        if (bytesRead === 0) break;
        used += bytesRead;
      }
      assert.equal(used, size, "Trial file changed during read");
      return bytes.subarray(0, size);
    } catch (error) {
      bytes.fill(0);
      throw error;
    }
  } finally { await handle.close(); }
}

export async function readWave(dir, record, maxSeconds = 30) {
  assert.match(record.file, /^[a-z0-9-]+\.wav$/u);
  assert.match(record.sha256, sha256Pattern);
  assert.ok(Number.isInteger(maxSeconds) && maxSeconds >= 1 && maxSeconds <= 30);
  const bytes = await readBounded(path.join(dir, record.file), headerSize + 2 * maxSeconds * sampleRate);
  try {
    assert.equal(digest(bytes), record.sha256, "Synthetic WAV hash mismatch: " + record.file);
    return decodeTrialWave(bytes, maxSeconds);
  } finally { bytes.fill(0); }
}

export async function writeTrialFile(dir, name, bytes) {
  assert.match(name, /^[a-z0-9-]+\.(?:wav|json|html)$/u);
  assert.ok(Buffer.isBuffer(bytes), "Expected artifact bytes");
  const destination = path.join(dir, name);
  const temporary = path.join(dir, "." + randomUUID());
  const handle = await open(temporary, "wx", 0o600);
  try {
    try { await handle.writeFile(bytes); }
    finally { await handle.close(); }
    try { await link(temporary, destination); }
    catch (error) {
      if (error.code !== "EEXIST") throw error;
      const existing = await readBounded(destination, bytes.length);
      try { assert.ok(existing.equals(bytes), "Trial output already exists with different content: " + name); }
      finally { existing.fill(0); }
    }
  } finally {
    try { await unlink(temporary); }
    catch (error) { if (error.code !== "ENOENT") throw error; }
  }
}

async function writeClip(dir, result, index, audio) {
  const file = `${result.source}-${result.arm}-${index}.wav`;
  const wav = encodeTrialWave(audio);
  try {
    await writeTrialFile(dir, file, wav);
    result.clips.push({index, text:sentences[index], file, sha256:digest(wav), seconds:audio.samples.length / sampleRate});
  } finally { wav.fill(0); }
}

async function openVoice(dir, result, takes, count) {
  const inverseCalibration = count === 6;
  const wordRepair = inverseCalibration;
  result.settings = {referenceClassifier:false, inverseCalibration, wordRepair};
  let model, profile;
  try {
    model = await createVoiceLabModel({referenceClassifier:false, inverseCalibration});
  } catch {
    result.failures.push({stage:"initialization", code:"model-unavailable"});
    return;
  }
  try {
    let fit;
    try { fit = await model.fitReadings(takes.slice(0, count), {synthesis:true, analysis:false}); }
    catch {
      result.failures.push({stage:"enrollment", code:"fit-error"});
      return;
    }
    profile = fit.profile;
    result.enrollment = fit.enrollment ?? {submitted:count, verified:profile ? count : null, used:profile ? count : 0};
    if (!profile) {
      result.status = "fit-rejected";
      return;
    }
    for (const [index, text] of sentences.entries()) {
      let audio;
      try { audio = await model.synthesizeText(profile, text, wordRepair ? {wordRepair:true} : {}); }
      catch {
        result.failures.push({index, stage:"generation", code:"synthesis-error"});
        continue;
      }
      try { await writeClip(dir, result, index, audio); }
      finally { audio.samples.fill(0); }
    }
  } finally {
    if (profile) model.revoke(profile);
    await model.close();
  }
}

async function qwen(dir, result, takes, count) {
  result.settings = {seeds, contextPairs:sentences.map(text => count === 2 ? [0, 1] : selectContextPair(text, Object.values(enrollment)))};
  let outputs;
  try { outputs = renderQwenTakes(takes, sentences, seeds, true, count === 2 ? "qwentwo" : "qwen"); }
  catch (error) {
    result.failures.push({stage:"generation", code:"qwen-worker-error"});
    if (/^Qwen generation failed \([^()\n]+\)$/u.test(error.message)) process.stderr.write(error.message + "\n");
    return;
  }
  result.enrollment = {submitted:count, used:count};
  try {
    for (const audio of outputs) await writeClip(dir, result, audio.text, audio);
  } finally {
    for (const audio of outputs) audio.samples.fill(0);
  }
}

async function renderArm(dir, source, takes, model, count) {
  const arm = model + (count === 2 ? "-two" : "-six");
  const name = `${source.id}-${arm}.json`;
  const sourceSha256 = digest(JSON.stringify(source));
  let prior;
  try { prior = await readJson(dir, name); }
  catch (error) { if (error.code !== "ENOENT") throw error; }
  if (prior) {
    assert.equal(prior.sourceSha256, sourceSha256, "Trial inputs differ from the saved arm");
    assert.ok(prior.version === 1 && prior.source === source.id && prior.arm === arm && Array.isArray(prior.failures) &&
      Array.isArray(prior.clips) && Object.hasOwn(clipCounts, prior.status) && prior.clips.length === clipCounts[prior.status],
      "Invalid saved arm");
    const indexes = new Set();
    for (const record of prior.clips) {
      assert.ok(Number.isInteger(record.index) && Object.hasOwn(sentences, record.index) && !indexes.has(record.index) &&
        record.text === sentences[record.index] && record.file === `${source.id}-${arm}-${record.index}.wav` &&
        typeof record.sha256 === "string" && sha256Pattern.test(record.sha256), "Invalid saved rendition record");
      indexes.add(record.index);
      (await readWave(dir, record, 30)).samples.fill(0);
    }
    return prior;
  }
  const result = {version:1, source:source.id, arm, sourceSha256, clips:[], failures:[]};
  await (model === "openvoice" ? openVoice : qwen)(dir, result, takes, count);
  result.status ??= result.clips.length === sentences.length ? "rendered" : result.clips.length ? "partial" : "failed";
  await writeTrialFile(dir, name, Buffer.from(JSON.stringify(result, null, 2) + "\n"));
  return result;
}

async function main() {
  const [sourceId, mode] = process.argv.slice(2);
  assert.ok(process.argv.length === 4 && sourceIds.includes(sourceId) && ["openvoice", "qwen", "all"].includes(mode),
    "Expected a fixed source ID and openvoice, qwen, or all");
  const dir = await checkedDir(path.join(root, ".care4/voice-evaluation/accent-transfer"));
  const source = selectSyntheticSource(await readJson(dir, "source-manifest.json"), sourceId);
  const takes = [];
  try {
    for (const record of source.reference) (await readWave(dir, record, 6)).samples.fill(0);
    for (const [index, record] of source.enrollment.entries()) {
      const audio = await readWave(dir, record, 6);
      try {
        const samples = capturePublicFixture(audio, 48000);
        takes.push({promptId:enrollments[index][0], sampleRate:16000, samples});
      } finally { audio.samples.fill(0); }
    }
    for (const model of mode === "all" ? ["openvoice", "qwen"] : [mode]) {
      for (const count of [2, 6]) {
        const {arm, status} = await renderArm(dir, source, takes, model, count);
        process.stdout.write(`${source.id} ${arm} ${status}\n`);
        if (status === "failed" || status === "partial") process.exitCode = 1;
      }
    }
  } finally { for (const take of takes) take.samples.fill(0); }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
