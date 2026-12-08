// Independent word comparison for a fixed local synthetic experiment.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {open, realpath} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import speech from "../static/js/asr-worker.js";
import {checkedDir, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {resample} from "./benchmark_voice_lab.mjs";
import {readWave} from "./render_voice_accent_transfer.mjs";
import {loadVoiceLabRuntime} from "./voice_lab_model.mjs";

export const speakers = ["kokoro", "kitten"];
export const arms = ["reference", "base-two", "base-six", "adapt-two", "adapt-six"];
export const sentences = [
  {text:"Please leave my glasses near the door.", targets:["glasses", "door"]},
  {text:"Do not put the warm towel on the chair.", targets:["warm", "chair"]},
];
const modelSha256 = "337db946188e4b3d0b4a2641dc30727a4792f70aeb1750f65a20fae471f9f217";
const rate = 16000;
const ctcLabels = "    |etaonihsrdlumwcfgypbvk'xjqz";
const wordList = text => text.toLowerCase().match(/[a-z]+/gu);
const caseKey = (speaker, arm, index) => `${speaker}-${arm}-${index}`;

export function validateManifest(manifest) {
  assert.ok(manifest?.version === 1 && manifest.syntheticOnly === true && Array.isArray(manifest.clips) &&
    manifest.clips.length <= speakers.length * arms.length * sentences.length, "Invalid synthetic output manifest");
  const byCase = new Map();
  for (const clip of manifest.clips) {
    const {speaker, arm, index, text, file, sha256} = clip;
    assert.ok(speakers.includes(speaker) && arms.includes(arm) && Number.isInteger(index) && sentences[index] &&
      sentences[index].text === text, "Unregistered synthetic clip");
    const key = caseKey(speaker, arm, index);
    assert.ok(!byCase.has(key) && file === `${key}.wav` && typeof sha256 === "string" &&
      /^[0-9a-f]{64}$/u.test(sha256), "Duplicate, unsafe, or unhashed synthetic clip");
    byCase.set(key, {speaker, arm, index, text, file, sha256});
  }
  return byCase;
}

export function alignWords(logits, expected, length) {
  const score = logits?.data;
  const frames = logits?.dims?.[1];
  let heard;
  try { heard = speech.decodeTranscript(logits); }
  catch (error) {
    if (error.message === "No recognized words") return null;
    throw error;
  }
  if (heard !== expected.join(" ")) return null;

  const labels = [0], positions = [-1];
  for (const [i, word] of expected.entries()) {
    if (i) { labels.push(4, 0); positions.push(-1, -1); }
    for (const letter of word) {
      labels.push(ctcLabels.indexOf(letter), 0);
      positions.push(i, -1);
    }
  }
  const width = labels.length;
  const trail = new Uint8Array(width * frames);
  let previous = new Float64Array(width).fill(-Infinity);
  let next = new Float64Array(width);
  previous[0] = 0;
  for (let t = 0; t < frames; t++) {
    for (let state = 0; state < width; state++) {
      const label = labels[state];
      let parent = state;
      if (state > 0 && previous[state - 1] > previous[parent]) parent = state - 1;
      if (state > 1 && label && label !== labels[state - 2] && previous[state - 2] > previous[parent]) parent = state - 2;
      trail[t * width + state] = state - parent;
      next[state] = previous[parent] + score[t * 32 + label];
    }
    [previous, next] = [next, previous];
  }
  let state = previous[width - 1] > previous[width - 2] ? width - 1 : width - 2;
  if (!Number.isFinite(previous[state])) return null;
  const bounds = expected.map(() => ({first:frames, last:-1}));
  for (let t = frames - 1; t >= 0; t--) {
    const word = bounds[positions[state]];
    if (word) { word.first = t; word.last = Math.max(t, word.last); }
    state -= trail[t * width + state];
  }
  if (bounds.some(word => word.first > word.last)) return null;
  const boundary = frame => Math.max(0, Math.min(length, Math.round(rate * (0.0125 + 0.020 * frame))));
  return bounds.map(({first, last}, i) => ({word:expected[i],
    start:boundary(i ? (bounds[i - 1].last + first) / 2 : first - 4),
    end:boundary(i + 1 < bounds.length ? (last + bounds[i + 1].first) / 2 : last + 6)}));
}

const windowLength = 400;
const spectrumLength = 400;
const filterCount = 24;
const shapeFrames = 12;
const coefficientCount = 12;
const window = Float64Array.from({length:windowLength}, (_, i) => 0.54 - 0.46 * Math.cos(2 * Math.PI * i / (windowLength - 1)));
const harmonics = Array.from({length:spectrumLength / 2 + 1}, (_, k) => {
  const angles = window.map((_, n) => 2 * Math.PI * k * n / spectrumLength);
  return [angles.map(Math.cos), angles.map(Math.sin)];
});
const bandEdges = Array.from({length:filterCount + 2}, (_, i) => 700 * ((1 + 7200 / 700) ** (i / (filterCount + 1)) - 1));
const bands = bandEdges.slice(1, -1).map((center, i) => {
  const left = bandEdges[i], right = bandEdges[i + 2];
  return harmonics.flatMap((_, k) => {
    const hz = k * rate / spectrumLength;
    if (hz <= left || hz >= right) return [];
    return [[k, hz < center ? (hz - left) / (center - left) : (right - hz) / (right - center)]];
  });
});
const dct = Array.from({length:coefficientCount}, (_, k) => bands.map((_, i) =>
  Math.cos(Math.PI * (k + 1) * (i + 0.5) / filterCount) / filterCount));

function cepstrum(samples, start) {
  const power = harmonics.map(([cosines, sines]) => {
    let real = 0, imag = 0;
    for (let i = 0; i < window.length; i++) {
      const value = window[i] * samples[start + i];
      real += value * cosines[i];
      imag += value * sines[i];
    }
    return real ** 2 + imag ** 2;
  });
  const energies = bands.map(band => band.reduce((sum, [k, weight]) => sum + weight * power[k], 0));
  const floor = Math.max(...energies) * 1e-6 + 1e-18;
  const logEnergy = energies.map(value => Math.log(Math.max(value, floor)));
  return dct.map(row => row.reduce((sum, value, i) => sum + value * logEnergy[i], 0));
}

export function describeSegment(samples, start, end) {
  const hop = 160;
  const powers = [];
  for (let i = start; i + windowLength <= end; i += hop) {
    let total = 0;
    for (let j = i; j < i + windowLength; j++) total += samples[j] ** 2;
    powers.push(total / windowLength);
  }
  if (!powers.length) return null;
  const limit = Math.max(1e-8, Math.max(...powers) * 0.003);
  const first = powers.findIndex(power => power >= limit);
  const last = powers.findLastIndex(power => power >= limit);
  if (first < 0 || last - first < 3) return null;
  const firstSample = start + first * hop;
  const lastSample = start + last * hop;
  const shape = Array.from({length:shapeFrames}, (_, i) =>
    cepstrum(samples, Math.round(firstSample + (lastSample - firstSample) * i / (shapeFrames - 1))));
  return {shape, start:firstSample, end:lastSample + windowLength};
}

export function wordDistance(a, b) {
  // A symmetric one-frame neighborhood absorbs modest timing shifts on the normalized grid.
  function oneWay(from, to) {
    return from.reduce((sum, frame, i) => {
      const nearby = to.slice(Math.max(0, i - 1), i + 2);
      const best = Math.min(...nearby.map(other =>
        frame.reduce((squared, value, k) => squared + (value - other[k]) ** 2, 0) / frame.length));
      return sum + best / from.length;
    }, 0);
  }
  return Math.sqrt((oneWay(a, b) + oneWay(b, a)) / 2);
}

async function pinnedRecognizer() {
  const file = path.join(root, ".care4/voice-models/wav2vec2-base-960h/model_q4.onnx");
  assert.equal(await realpath(file), file);
  const handle = await open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size === 89834049, "Unexpected recognition model size");
    const bytes = Buffer.alloc(stat.size);
    for (let read = 0; read < bytes.length;) {
      const {bytesRead} = await handle.read(bytes, read, bytes.length - read, read);
      assert.ok(bytesRead > 0, "Incomplete recognition model");
      read += bytesRead;
    }
    assert.equal(createHash("sha256").update(bytes).digest("hex"), modelSha256, "Unexpected recognition model hash");
    return bytes;
  } finally { await handle.close(); }
}

async function measureClip(ort, session, dir, clip, targets) {
  const samples = resample(await readWave(dir, clip));
  const missing = reason => new Map(targets.map(word => [word, {reason}]));
  let normalized, input, outputs;
  try {
    if (samples.length < rate / 4 || samples.length > 12 * rate) return missing("clip-out-of-range");
    normalized = samples.slice();
    try { speech.normalizeSamples({samples:normalized, sampleRate:rate}); }
    catch (error) {
      if (error.message === "No usable signal") return missing("quiet-clip");
      throw error;
    }
    input = new ort.Tensor("float32", normalized, [1, normalized.length]);
    try { outputs = await session.run({input_values:input}); }
    catch { return missing("recognizer-error"); }
    const words = alignWords(outputs.logits, wordList(clip.text), samples.length);
    if (!words) return missing("script-not-confirmed");
    return new Map(words.filter(w => targets.includes(w.word)).map(({word, start, end}) => {
      const description = describeSegment(samples, start, end);
      return [word, description ? {sha256:clip.sha256, shape:description.shape, start:description.start / rate,
        end:description.end / rate, relativeStart:description.start / samples.length} : {reason:"insufficient-word-audio"}];
    }));
  } finally {
    samples.fill(0);
    normalized?.fill(0);
    input?.dispose();
    for (const output of Object.values(outputs ?? {})) {
      output.data.fill(0);
      output.dispose();
    }
  }
}

export function compareWord(details, lookup) {
  const {speaker, arm, index, word} = details;
  const other = speakers.find(id => id !== speaker);
  const get = (id, key) => lookup.get(caseKey(id, key, index))?.get(word) ?? {reason:"missing-clip"};
  const output = get(speaker, arm), target = get(speaker, "reference"), alternative = get(other, "reference");
  const view = ({shape, ...values}) => values;
  const evidence = {output:view(output), targetReference:view(target), otherReference:view(alternative)};
  if ([output, target, alternative].some(item => item.reason)) return {...details, status:"missing-alignment", ...evidence};
  const targetDistance = wordDistance(output.shape, target.shape);
  const otherDistance = wordDistance(output.shape, alternative.shape);
  return {...details, status:"measured", ...evidence, targetDistance, otherDistance, margin:otherDistance - targetDistance,
    absoluteDurationErrorMs:1000 * Math.abs((output.end - output.start) - (target.end - target.start)),
    absoluteRelativeStartError:Math.abs(output.relativeStart - target.relativeStart)};
}

export function trialName(args) {
  if (args.length === 0) return "weight-adapter-v1";
  assert.ok(args.length === 1 && ["--decoder", "--anchor"].includes(args[0]),
    "Expected no arguments, --decoder, or --anchor");
  return args[0] === "--decoder" ? "decoder-adapter-v1" : "anchor-adapter-v1";
}

async function measure(trial) {
  const dir = await checkedDir(path.join(root, ".care4/voice-evaluation", trial));
  const clips = validateManifest(await readJson(dir, "outputs.json"));
  const [ort, weights] = await Promise.all([loadVoiceLabRuntime(), pinnedRecognizer()]);
  const session = await ort.InferenceSession.create(weights, {executionProviders:["wasm"], logSeverityLevel:4});
  const lookup = new Map(), rows = [];
  try {
    for (const [key, clip] of clips) lookup.set(key, await measureClip(ort, session, dir, clip, sentences[clip.index].targets));
    for (const speaker of speakers) for (const arm of arms.slice(1)) for (const [index, sentence] of sentences.entries()) {
      for (const word of sentence.targets) rows.push(compareWord({speaker, arm, index, word}, lookup));
    }
  } finally {
    for (const result of lookup.values()) for (const {shape} of result.values()) {
      if (shape) for (const frame of shape) frame.fill(0);
    }
    await session.release();
  }
  const summary = arms.slice(1).map(arm => {
    const group = rows.filter(row => row.arm === arm);
    const measured = group.filter(row => row.status === "measured");
    const mean = field => measured.length ? measured.reduce((total, row) => total + row[field], 0) / measured.length : null;
    return {arm, planned:group.length, measured:measured.length, closerToTarget:measured.filter(row => row.margin > 0).length,
      meanMargin:mean("margin"), meanTargetDistance:mean("targetDistance"), meanOtherDistance:mean("otherDistance"),
      meanAbsoluteDurationErrorMs:mean("absoluteDurationErrorMs"), meanAbsoluteRelativeStartError:mean("absoluteRelativeStartError")};
  });
  const diagnostic = trial === "anchor-adapter-v1" ? {trial, analysis:"Post-hoc fixed-anchor word acoustic diagnostic"} : {};
  return {version:1, syntheticOnly:true, ...diagnostic, sentences, modelSha256,
    method:{alignment:"Pinned Wav2Vec2 Base 960h Q4. Exact greedy sentence required before CTC forced alignment.",
      distance:"Outer silence trimmed by word-frame energy. Twelve time-normalized log-Mel cepstral frames omit coefficient zero. A symmetric one-frame neighborhood accounts for local timing changes.",
      reference:"Both references say the same word in the same sentence. Voice, pronunciation, and synthesizer can all affect the distance. Speaker identity requires independent evidence."},
    summary, rows};
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  measure(trialName(process.argv.slice(2))).then(result => process.stdout.write(JSON.stringify(result, null, 2) + "\n"))
    .catch(error => { console.error(error.message); process.exitCode = 1; });
}
