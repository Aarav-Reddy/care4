// Local adult self-use speech trial. Public templates use fixed words and two publisher presets.
import { createHash } from "node:crypto";
import { constants } from "node:fs";
import { open, realpath } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import kitten from "../static/js/kitten-worker.js";
import recognition from "../static/js/asr-worker.js";
import { estimatePitchHz, fitPitchProjection, steerPitchHead, seedVoiceGenerator } from "./voice_lab_pitch.mjs";
import { ACCENT_PROMPTS, alignAccentWords, analyzeAccent, applyAccentPhones, combineAccentReadings } from "./voice_lab_accent.mjs";
import { EXTRA_ENROLLMENT_PROMPTS } from "./voice_enrollment.mjs";
import { basePracticePhones, validatePracticeText } from "./voice_lab_text.mjs";
import { applyResponse, clearResponse, fitResponse, measureResponse } from "./voice_lab_response.mjs";
import { preservePracticeWords } from "./voice_word_repair.mjs";

export {ACCENT_PROMPTS as ENROLLMENT_PROMPTS, validatePracticeText};

export const PROMPTS = Object.freeze({more: "I need more time.", after: "Please look after me."});
export const PHRASES = Object.freeze({
  wait: "Please wait a moment.",
  time: "Could you give me more time?",
  task: "After the last task, please wait.",
});
const phrases = Object.freeze({...PROMPTS, ...PHRASES});
const styles = Object.freeze({
  plain: "PLAIN.STANDARD.CLEAR",
  non_rhotic: "NON_RHOTIC.STANDARD.CLEAR",
  broad_a: "BROAD_A.STANDARD.CLEAR",
});
const alternatives = Object.freeze({more: "non_rhotic", after: "broad_a"});
const features = Object.freeze({more: "Word-final R sound in more", after: "First vowel in after"});
const root = fileURLToPath(new URL("../.care4/voice-models/", import.meta.url));
const runtime = "onnxruntime-web/";
const tts = "kitten-nano-0.8-int8/";
const pins = {
  runtime: [runtime + "ort.wasm.min.mjs", 49997, "d5a6d7bc8ee587648fb3742dde8c0094d17cbd3822a68bbec8ddfcd4f2adb88e"],
  glue: [runtime + "ort-wasm-simd-threaded.mjs", 24274, "5687566b1bc1c8cf628d76c2ddb16b2a3b81a7997273d4666564880495088e57"],
  wasm: [runtime + "ort-wasm-simd-threaded.wasm", 12361745, "be0e129949062ad50290ef94683fac8be5bb6156f709e030b7a5f1661a2f6c17"],
  tts: [tts + "kitten_tts_nano_v0_8.onnx", 24369971, "f7b0afcbee92870b32b8e0276d855b954dc25470c9f051b376ac7eee537c76fc"],
  presets: [tts + "voices.npz", 3278902, "8aa7cee235abb0739cb51e6559685f65a4dacd95568833d05699b1633f519b3f"],
  asr: ["wav2vec2-base-960h/model_q4.onnx", 89834049, "337db946188e4b3d0b4a2641dc30727a4792f70aeb1750f65a20fae471f9f217"],
};

async function readPinned([relative, size, hash]) {
  const absolute = path.join(root, relative);
  if (await realpath(absolute) !== absolute) throw new Error("Unexpected speech asset path");
  const handle = await open(absolute, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const info = await handle.stat();
    if (!info.isFile() || info.size !== size) throw new Error("Unexpected speech asset size");
    const bytes = Buffer.alloc(size);
    let offset = 0;
    while (offset < size) {
      const {bytesRead} = await handle.read(bytes, offset, size - offset, offset);
      if (bytesRead === 0) throw new Error("Incomplete speech asset");
      offset += bytesRead;
    }
    if (createHash("sha256").update(bytes).digest("hex") !== hash) throw new Error("Invalid speech asset");
    return bytes;
  } finally {
    await handle.close();
  }
}

function runtimeModule(bytes, asset) {
  // Execute the verified bytes. ORT needs a file URL for Node's createRequire.
  const base = pathToFileURL(path.join(root, asset[0])).href;
  const source = bytes.toString("utf8").replaceAll("import.meta.url", JSON.stringify(base));
  return "data:text/javascript;base64," + Buffer.from(source).toString("base64");
}

function unpackPreset(archive, offset, expectedName) {
  // These offsets refer only to the two uncompressed NPY entries in this exact pinned archive.
  const headerSize = 30;
  const nameSize = archive.readUInt16LE(offset + 26);
  const dataStart = offset + headerSize + nameSize + archive.readUInt16LE(offset + 28);
  if (archive.readUInt32LE(offset) !== 0x04034b50 || archive.readUInt16LE(offset + 8) !== 0 ||
      archive.toString("ascii", offset + headerSize, offset + headerSize + nameSize) !== expectedName ||
      archive.toString("ascii", dataStart + 1, dataStart + 6) !== "NUMPY") {
    throw new Error("Unexpected public voice bank");
  }
  const start = dataStart + 10 + archive.readUInt16LE(dataStart + 8);
  // Buffer offsets can be unaligned. Copy bytes to an aligned ArrayBuffer.
  const data = Uint8Array.from(archive.subarray(start, start + 400 * 256 * 4));
  const preset = new Float32Array(data.buffer);
  if (preset.length !== 400 * 256 || !preset.every(Number.isFinite)) throw new Error("Invalid public voice bank");
  return preset;
}

function validateRecording(audio) {
  const {sampleRate, samples} = audio ?? {};
  if (!audio || !Object.hasOwn(audio, "samples") || !Object.hasOwn(audio, "sampleRate") ||
      Object.keys(audio).length !== 2 || !(samples instanceof Float32Array) || !(samples.buffer instanceof ArrayBuffer) ||
      !Number.isInteger(sampleRate) || sampleRate < 8000 || sampleRate > 48000 ||
      samples.length < sampleRate * 0.12 || samples.length > sampleRate * 6) {
    throw new Error("Invalid recording dimensions");
  }
  let clipped = 0;
  let peak = 0;
  for (const sample of samples) {
    if (!Number.isFinite(sample) || Math.abs(sample) > 1) throw new Error("Invalid recording samples");
    if (Math.abs(sample) >= 0.995) clipped++;
    peak = Math.max(peak, Math.abs(sample));
  }
  return peak >= 0.012 && clipped / samples.length < 0.012;
}

function resample(samples, sourceRate, rate) {
  // Average the overlap between input and output sample intervals.
  const ratio = sourceRate / rate;
  const output = new Float32Array(Math.floor(samples.length / ratio));
  for (let i = 0; i < output.length; i++) {
    const start = i * ratio;
    const end = Math.min(samples.length, (i + 1) * ratio);
    let sum = 0;
    for (let j = Math.floor(start); j < end; j++) {
      sum += samples[j] * (Math.min(j + 1, end) - Math.max(j, start));
    }
    output[i] = sum / (end - start);
  }
  return output;
}

const windowSize = 240;
const bins = [125, 200, 300, 410, 530, 670, 820, 990, 1180, 1400, 1650, 1950, 2300, 2700, 3150, 3650];
const coefficients = bins.flatMap(hz => [-32, 0, 32].map(delta => 2 * Math.cos(2 * Math.PI * (hz + delta) / 8000)));
const windowFunction = Float64Array.from({length: windowSize}, (_, i) =>
  0.5 - 0.5 * Math.cos(2 * Math.PI * i / (windowSize - 1)));

function describe(audio) {
  const pcm = resample(audio.samples, audio.sampleRate, 8000);
  const step = 80;
  if (pcm.length < windowSize + 7 * step) {
    pcm.fill(0);
    return null;
  }
  const frames = 1 + Math.floor((pcm.length - windowSize) / step);
  const powers = new Float64Array(frames);
  const work = new Float64Array(windowSize);
  try {
    let loudest = 0;
    for (let f = 0; f < frames; f++) {
      let energy = 0;
      for (let j = 0; j < windowSize; j++) energy += pcm[f * step + j] ** 2;
      powers[f] = energy / windowSize;
      loudest = Math.max(loudest, powers[f]);
    }
    const threshold = Math.max(0.000004, loudest * 0.008);
    const start = powers.findIndex(power => power >= threshold);
    const end = powers.findLastIndex(power => power >= threshold);
    if (start < 0 || end - start < 7) return null;
    const slices = 14;
    const shape = new Float64Array(slices * bins.length);
    for (let s = 0; s < slices; s++) {
      const frame = Math.round(start + (end - start) * s / (slices - 1));
      for (let j = 0; j < windowSize; j++) work[j] = pcm[frame * step + j] * windowFunction[j];
      let total = 0;
      for (let c = 0; c < coefficients.length; c++) {
        let older = 0;
        let previous = 0;
        const coefficient = coefficients[c];
        for (const sample of work) {
          const current = sample + coefficient * previous - older;
          older = previous;
          previous = current;
        }
        const energy = Math.max(0, previous ** 2 + older ** 2 - coefficient * older * previous);
        shape[s * bins.length + Math.floor(c / 3)] += energy;
        total += energy;
      }
      for (let b = 0; b < bins.length; b++) {
        const index = s * bins.length + b;
        shape[index] = Math.log1p(500 * shape[index] / Math.max(total, 1e-12));
      }
    }
    return {shape, duration: ((end - start) * step + windowSize) / 8000,
      pitch: estimatePitchHz(audio.samples, audio.sampleRate)};
  } finally {
    work.fill(0);
    powers.fill(0);
    pcm.fill(0);
  }
}

function spectrumDistance(a, b) {
  let sum = 0;
  for (let i = 0; i < a.shape.length; i++) sum += (a.shape[i] - b.shape[i]) ** 2;
  return Math.sqrt(sum / a.shape.length);
}

function wordDistance(target, example, first, last, groups) {
  // Average adjacent time slices and omit the lowest and highest bands.
  // The remaining bands cover the main vowel resonances in these two words.
  let sum = 0;
  let count = 0;
  for (let group = 0; group < groups; group++) {
    const start = first + Math.floor(group * (last - first) / groups);
    const end = first + Math.floor((group + 1) * (last - first) / groups);
    for (let band = 2; band < bins.length - 1; band++) {
      let difference = 0;
      for (let frame = start; frame < end; frame++) {
        const i = frame * bins.length + band;
        difference += target.shape[i] - example.shape[i];
      }
      sum += (difference / (end - start)) ** 2;
      count++;
    }
  }
  return Math.sqrt(sum / count);
}

export function matchPronunciation(id, observed, plain, alternate) {
  if (!observed?.word || !observed.prefix) return null;
  // Select the comparison voice from the two preceding words. Never compare
  // a plain reading from one voice with an alternate reading from another.
  const pairs = plain.map((a, i) => {
    const b = alternate[i];
    const contexts = [a.prefix, b.prefix].filter(Boolean);
    const distance = contexts.reduce((sum, context) => sum + fitCost(observed.prefix, context), 0);
    return {a, b, distance:contexts.length ? distance / contexts.length : Infinity};
  }).sort((a, b) => a.distance - b.distance);
  const {a, b, distance} = pairs[0];
  if (!a.word || !b.word || !Number.isFinite(distance) || distance > 1.3) return null;
  const voicePair = [a, b];
  const full = voicePair.map(example => wordDistance(observed.word, example.word, 0, 14, 7));
  const vowel = voicePair.map(example => id === "more" ?
    wordDistance(observed.word, example.word, 6, 12, 2) :
    wordDistance(observed.word, example.word, 1, 7, 2));
  const winner = full[0] < full[1] ? 0 : 1;
  const other = 1 - winner;
  if (full[winner] > 1.15 || full[other] - full[winner] < Math.max(0.07, full[other] * 0.1) ||
      vowel[other] - vowel[winner] < Math.max(0.045, vowel[other] * 0.08)) return null;
  return voicePair[winner].variant;
}

function fitCost(target, reference) {
  const spectrum = spectrumDistance(target, reference);
  const duration = Math.abs(Math.log(target.duration / reference.duration));
  const pitch = target.pitch && reference.pitch ?
    Math.min(1, Math.abs(Math.log2(target.pitch / reference.pitch))) : 0;
  return spectrum + 0.12 * duration + 0.15 * pitch;
}

function projectedMix(target, left, right) {
  // Project the observed spectral envelope onto the line between neighboring
  // public features. Measure the real model output before accepting this estimate.
  let dot = 0;
  let squared = 0;
  for (let i = 0; i < target.shape.length; i++) {
    const start = left.utterance.shape[i];
    const step = right.utterance.shape[i] - start;
    dot += (target.shape[i] - start) * step;
    squared += step * step;
  }
  const fraction = squared > 1e-8 ? dot / squared : 0;
  if (fraction < 0.08 || fraction > 0.92) return null;
  return left.mix + (right.mix - left.mix) * fraction;
}

function publicSettings(settings) {
  const {mix = 0, variant = "plain", speed = 0.8, pitchSemitones = 0} = settings ?? {};
  if (settings != null && (typeof settings !== "object" || Array.isArray(settings) ||
      Object.keys(settings).some(key => !["mix", "variant", "speed", "pitchSemitones"].includes(key)))) {
    throw new Error("Unsupported synthesis setting");
  }
  if (!Number.isFinite(mix) || mix < 0 || mix > 1 || typeof variant !== "string" || !Object.hasOwn(styles, variant) ||
      !Number.isFinite(speed) || speed < 0.55 || speed > 1.2 || ![-3, 0, 3].includes(pitchSemitones)) {
    throw new Error("Unsupported synthesis controls");
  }
  return {mix, variant, speed, pitchSemitones};
}

async function initializeRuntime() {
  const [runtimeBytes, glue, wasm] = await Promise.all([pins.runtime, pins.glue, pins.wasm].map(readPinned));
  const ort = await import(runtimeModule(runtimeBytes, pins.runtime));
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.proxy = false;
  ort.env.logLevel = "fatal";
  ort.env.wasm.wasmPaths = {mjs: runtimeModule(glue, pins.glue)};
  ort.env.wasm.wasmBinary = wasm;
  return ort;
}

let publicRuntime;
export function loadVoiceLabRuntime() {
  publicRuntime ??= initializeRuntime().catch(error => {
    publicRuntime = null;
    throw error;
  });
  return publicRuntime;
}

export async function createVoiceLabModel(options = {}) {
  const {anchorOnly = false, neuralTone = true, referenceClassifier = true, inverseCalibration = false} = options;
  if (typeof anchorOnly !== "boolean" || typeof neuralTone !== "boolean" || typeof referenceClassifier !== "boolean" ||
      typeof inverseCalibration !== "boolean" ||
      Object.keys(options).some(key => !["anchorOnly", "neuralTone", "referenceClassifier", "inverseCalibration"].includes(key))) {
    throw new Error("Unsupported model options");
  }
  const [ort, weights, archive, speechWeights] = await Promise.all([
    loadVoiceLabRuntime(), ...[pins.tts, pins.presets, pins.asr].map(readPinned),
  ]);
  const first = unpackPreset(archive, 0, "expr-voice-2-m.npy");
  const second = unpackPreset(archive, 409796, "expr-voice-2-f.npy");
  const asr = await ort.InferenceSession.create(speechWeights, {executionProviders:["wasm"], logSeverityLevel:4});
  const sessions = new Map();
  const templates = new Map();
  const profiles = new Map();
  const closing = new Set();
  let busy = false;
  let closed = false;

  async function run(operation) {
    if (busy || closed) throw new Error("Speech model unavailable");
    busy = true;
    try {
      return await operation();
    } finally {
      busy = false;
    }
  }

  async function renderText(text, {mix, variant, speed, pitchSemitones}, role, accent, speakerEngine) {
    const key = role + "/" + pitchSemitones;
    if (!speakerEngine && !sessions.has(key)) {
      const checkpoint = pitchSemitones === 0 ? weights : steerPitchHead(weights, pitchSemitones);
      sessions.set(key, await kitten.createSynthesizer(ort, seedVoiceGenerator(checkpoint, role), first));
    }
    const start = text.length * 256;
    const row = Float32Array.from(first.subarray(start, start + 256),
      (x, i) => x + mix * (second[start + i] - x));
    try {
      const resolver = accent ? (word, known, next) => applyAccentPhones(word,
        known ?? basePracticePhones(word), accent, next && /^[a-z]/u.test(next) ? basePracticePhones(next) : undefined) : null;
      const engine = speakerEngine ?? sessions.get(key);
      const audio = await engine(text, styles[variant], row, speed, resolver);
      let peak = 1;
      for (const value of audio.samples) peak = Math.max(peak, Math.abs(value));
      if (peak > 1) {
        for (let i = 0; i < audio.samples.length; i++) audio.samples[i] /= peak;
      }
      return audio;
    } finally {
      row.fill(0);
    }
  }

  async function render(id, settings, role = "challenge") {
    if (typeof id !== "string" || !Object.hasOwn(phrases, id)) throw new Error("Unknown script");
    return renderText(phrases[id], settings, role, null);
  }

  async function recognize(audio, decode) {
    const pcm = resample(audio.samples, audio.sampleRate, 16000);
    let input;
    let outputs;
    try {
      if (pcm.length < 4000) return null;
      try {
        recognition.normalizeSamples({samples: pcm, sampleRate: 16000});
      } catch {
        return null;
      }
      input = new ort.Tensor("float32", pcm, [1, pcm.length]);
      outputs = await asr.run({input_values: input});
      try {
        return decode(outputs.logits);
      } catch (error) {
        if (error.message === "No recognized words") return null;
        throw error;
      }
    } finally {
      pcm.fill(0);
      input?.dispose();
      for (const tensor of Object.values(outputs ?? {})) {
        if (tensor.data instanceof Float32Array) tensor.data.fill(0);
        tensor.dispose();
      }
    }
  }

  async function locateWord(audio, id) {
    return recognize(audio, logits => {
      const expected = PROMPTS[id].toLowerCase().replace(".", "");
      if (recognition.decodeTranscript(logits) !== expected) return null;
      // The verified greedy CTC transcript contains four words. Bound the third
      // word between its neighbors' emissions. The encoder stride is 20 ms.
      const words = [];
      let word = null;
      for (let frame = 0; frame < logits.dims[1]; frame++) {
        const row = logits.data.subarray(frame * 32, (frame + 1) * 32);
        let token = 0;
        for (let j = 1; j < row.length; j++) if (row[j] > row[token]) token = j;
        if (token === 4) word = null;
        if (token <= 4) continue;
        if (!word) {
          word = {first:frame, last:frame};
          words.push(word);
        }
        word.last = frame;
      }
      if (words.length !== 4) return null;
      const midpoint = (left, right) => Math.round(audio.sampleRate * (0.0125 + 0.01 * (left.last + right.first)));
      const start = midpoint(words[1], words[2]);
      return {prefix: {sampleRate:audio.sampleRate, samples:audio.samples.subarray(0, start)},
        word: {sampleRate:audio.sampleRate, samples:audio.samples.subarray(start, midpoint(words[2], words[3]))}};
    });
  }

  async function getTemplates(id, variant) {
    const key = id + "/" + variant;
    if (!templates.has(key)) {
      const list = [];
      for (const mix of [0, 0.5, 1]) {
        for (let attempt = 0; attempt < 2; attempt++) {
          const example = await render(id, publicSettings({mix, variant}), "reference");
          try {
            const utterance = describe(example);
            if (!utterance) throw new Error("Public reference unavailable");
            const segment = await locateWord(example, id);
            const word = segment ? describe(segment.word) : null;
            const prefix = segment ? describe(segment.prefix) : null;
            if ((!word || !prefix) && attempt === 0) continue;
            list.push({mix, variant, utterance, word, prefix});
            break;
          } finally {
            example.samples.fill(0);
          }
        }
      }
      templates.set(key, list);
    }
    return templates.get(key);
  }

  async function fitMixture(id, variant, target, anchor) {
    const base = anchor.template;
    let best = {mix:base.mix, cost:anchor.cost, duration:base.utterance.duration, pitch:base.utterance.pitch};
    if (anchorOnly) return best;
    const anchors = await getTemplates(id, variant);
    // At most two additional real inference calls. Only stock descriptors enter the cache.
    for (let i = 1; i < anchors.length; i++) {
      const mix = projectedMix(target, anchors[i - 1], anchors[i]);
      if (mix === null) continue;
      const candidate = await render(id, publicSettings({mix, variant}), "reference");
      let description;
      try {
        description = describe(candidate);
        if (!description) continue;
        const cost = fitCost(target, description);
        if (cost < best.cost && cost < anchor.cost - Math.max(0.025, anchor.cost * 0.03)) {
          best = {mix, cost, duration:description.duration, pitch:description.pitch};
        }
      } finally {
        candidate.samples.fill(0);
        description?.shape.fill(0);
      }
    }
    return best;
  }

  async function fit(recording, requestedPurposes, id) {
    if (typeof id !== "string" || !Object.hasOwn(PROMPTS, id) || !requestedPurposes ||
        !Object.hasOwn(requestedPurposes, "analysis") || !Object.hasOwn(requestedPurposes, "synthesis") ||
        Object.keys(requestedPurposes).length !== 2) throw new Error("Invalid speech purpose or prompt");
    const purposes = {analysis: requestedPurposes.analysis, synthesis: requestedPurposes.synthesis};
    if (typeof purposes.analysis !== "boolean" || typeof purposes.synthesis !== "boolean" ||
        (!purposes.analysis && !purposes.synthesis)) throw new Error("Invalid speech purpose or prompt");
    const uncertain = reason => ({
      profile: null,
      analysis: purposes.analysis ? {status: "uncertain", feature: features[id], match: null, reason} : null,
    });
    if (!validateRecording(recording)) return uncertain("Insufficient signal or clipping.");
    const audio = {sampleRate: recording.sampleRate, samples: Float32Array.from(recording.samples)};
    let target;
    let observed;
    try {
      const segment = await locateWord(audio, id);
      if (!segment) return uncertain("The local recognizer could not confirm the displayed phrase.");
      target = describe(audio);
      if (purposes.analysis) observed = {word:describe(segment.word), prefix:describe(segment.prefix)};
    } finally {
      audio.samples.fill(0);
    }
    if (!target) return uncertain("Insufficient audible speech.");
    try {
      const variants = purposes.analysis ? ["plain", alternatives[id]] : ["plain"];
      const candidates = [];
      for (const variant of variants) {
        for (const template of await getTemplates(id, variant)) {
          candidates.push({template, cost:fitCost(target, template.utterance)});
        }
      }
      candidates.sort((a, b) => a.cost - b.cost);
      const best = candidates[0];
      if (best.cost > 1.65) return uncertain("Recording differs from the available sound examples.");
      let analysis = null;
      let variant = "plain";
      if (purposes.analysis) {
        const match = matchPronunciation(id, observed, await getTemplates(id, "plain"),
          await getTemplates(id, alternatives[id]));
        if (match) {
          variant = match;
          analysis = {status:"match", feature:features[id], match:variant,
            reason:"The whole word and its vowel region were closer to the same public pronunciation example."};
        } else {
          analysis = uncertain("The matched public voice did not give a clear result for both the word and its vowel region.").analysis;
        }
      }
      let profile = null;
      if (purposes.synthesis) {
        const anchor = candidates.find(entry => entry.template.variant === variant);
        const reference = await fitMixture(id, variant, target, anchor);
        const delta = target.pitch && reference.pitch ? 12 * Math.log2(target.pitch / reference.pitch) : 0;
        const pitchSemitones = Math.abs(delta) >= 2 ? 3 * Math.sign(delta) : 0;
        const speed = Math.max(0.55, Math.min(1.2, 0.8 * reference.duration / target.duration));
        profile = Object.freeze(Object.create(null));
        profiles.set(profile, {mix:reference.mix, variant, speed, pitchSemitones});
      }
      return {profile, analysis};
    } finally {
      target.shape.fill(0);
      observed?.word?.shape.fill(0);
      observed?.prefix?.shape.fill(0);
    }
  }

  const align = (audio, id, referenceOptions) => recognize(audio, logits => alignAccentWords(audio, logits, id, referenceOptions));

  function proposedMixture(targets, anchors) {
    // Find a continuous speaker blend using both enrollment sentences at once.
    // Project onto each neighboring pair, then check the best projection with fresh synthesis.
    let best = null;
    for (let i = 0; i < anchors.length - 1; i++) {
      let dot = 0, norm = 0;
      for (let k = 0; k < targets.length; k++) {
        const left = anchors[i].descriptions[k].shape, right = anchors[i+1].descriptions[k].shape;
        for (let j = 0; j < left.length; j++) {
          const direction = right[j] - left[j];
          dot += direction * (targets[k].shape[j] - left[j]);
          norm += direction ** 2;
        }
      }
      const t = Math.min(1, Math.max(0, dot / Math.max(norm, 1e-12)));
      if (t < 0.08 || t > 0.92) continue;
      let squared = 0;
      for (let k = 0; k < targets.length; k++) {
        const left = anchors[i].descriptions[k].shape, right = anchors[i+1].descriptions[k].shape;
        for (let j = 0; j < left.length; j++) squared += (targets[k].shape[j]-left[j]-t*(right[j]-left[j])) ** 2;
      }
      if (!best || squared < best.squared) best = {squared, mix:anchors[i].mix + t*(anchors[i+1].mix-anchors[i].mix)};
    }
    return best?.mix;
  }

  async function fitAcoustics(fit, standardConverter = null) {
    const {ids, targets, references, sources, mixture, accent, extended, comparison} = fit;
    const shifts = targets.flatMap((t,i) => t.pitch && references[i].pitch ?
      [12 * Math.log2(t.pitch / references[i].pitch)] : []);
    const shift = shifts.reduce((s,x) => s+x,0) / Math.max(1, shifts.length);
    const pitchSemitones = Math.max(-7, Math.min(7, shift));
    const measured = targets.reduce((sum,t) => sum+t.duration,0);
    const generated = references.reduce((sum,t) => sum+t.duration,0);
    const settings = publicSettings({mix:mixture, speed:Math.max(0.55,Math.min(1.2,0.8*generated/measured))});
    const fitInverse = extended && inverseCalibration && neuralTone && ids.length >= 4;
    const responsePairs = [], matchedRenders = [];
    let response, converter = standardConverter, pitchEngine, calibration;
    try {
      calibration = await kitten.createSynthesizer(ort,fitPitchProjection(weights,pitchSemitones,"reference"),first);
      for (const [k,id] of ids.entries()) {
        const reference = await renderText(fit.prompts[id], settings, "reference", accent, calibration);
        if (fitInverse) matchedRenders.push(reference);
        try {
          responsePairs.push([measureResponse(sources[k]), measureResponse(reference)]);
        } finally { if (!fitInverse) reference.samples.fill(0); }
      }
      await calibration.close();
      calibration = null;
      response = fitResponse(responsePairs);
      if (neuralTone && !converter) {
        const {createToneConverter} = await import("./voice_neural_tone.mjs");
        if (fitInverse) {
          for (const [k, audio] of matchedRenders.entries()) matchedRenders[k] = applyResponse(audio, response);
        }
        converter = await createToneConverter(sources, "consensus", fitInverse ? matchedRenders : null, comparison);
      }
      pitchEngine = await kitten.createSynthesizer(ort,fitPitchProjection(weights,pitchSemitones,"challenge"),first);
      const profile = Object.freeze(Object.create(null));
      profiles.set(profile, {...settings, extended, accent, response, converter, pitchEngine});
      response = null;
      converter = null;
      pitchEngine = null;
      return profile;
    } finally {
      for (const pair of responsePairs) for (const entry of pair) clearResponse(entry);
      for (const audio of matchedRenders) audio.samples.fill(0);
      clearResponse(response);
      await Promise.all([converter?.close(), calibration?.close(), pitchEngine?.close()]);
    }
  }

  async function fitReadings(readings, purposes, comparison = false) {
    const coreIds = Object.keys(ACCENT_PROMPTS);
    const extraIds = Object.keys(EXTRA_ENROLLMENT_PROMPTS);
    const extended = readings?.length === coreIds.length + extraIds.length;
    if (!Array.isArray(readings) || (!extended && readings.length !== coreIds.length) || !purposes ||
        typeof purposes.analysis !== "boolean" || typeof purposes.synthesis !== "boolean" ||
        !Object.hasOwn(purposes,"analysis") || !Object.hasOwn(purposes,"synthesis") ||
        Object.keys(purposes).length !== 2 || !(purposes.analysis || purposes.synthesis) ||
        (extended && !purposes.synthesis) || (comparison && !extended)) throw new Error("Invalid enrollment");
    const {analysis, synthesis} = purposes;
    const expectedIds = extended ? [...coreIds, ...extraIds] : coreIds;
    const prompts = {...ACCENT_PROMPTS,...EXTRA_ENROLLMENT_PROMPTS};
    const sources = [];
    const verifiedSources = [];
    const details = [];
    const ids = [];
    const targets = [];
    let verified = 0;
    function result(profile, feedback, standardProfile = null) {
      const output = {profile, analysis:feedback};
      if (comparison) output.standardProfile = standardProfile;
      if (extended) output.enrollment = {submitted:expectedIds.length, verified, used:profile ? verified : 0};
      if (extended && inverseCalibration && profile) output.enrollment.inverseSelected = Boolean(profiles.get(profile)?.converter?.calibrated);
      return output;
    }
    function unavailable(reason) {
      return result(null, analysis ? {...combineAccentReadings([]), reason} : null);
    }
    try {
      for (const id of expectedIds) {
        const take = readings.find(r => r?.promptId === id);
        if (!take || Object.keys(take).length !== 3 ||
            !["promptId","samples","sampleRate"].every(key => Object.hasOwn(take, key))) throw new Error("Invalid reading");
        const audio = {samples:take.samples, sampleRate:take.sampleRate};
        // Keep the input position even when the recording is silent or clipped.
        sources.push(validateRecording(audio) ? {samples:audio.samples.slice(), sampleRate:audio.sampleRate} : null);
      }
      const segments = [];
      for (const [k, id] of expectedIds.entries()) {
        if (!sources[k]) continue;
        if (Object.hasOwn(EXTRA_ENROLLMENT_PROMPTS,id)) {
          const expected = prompts[id].toLowerCase().replace(/[.!?]$/u, "");
          if (!await recognize(sources[k], logits => recognition.decodeTranscript(logits) === expected)) continue;
          const target = describe(sources[k]);
          if (target) {
            details.push({id, audio:sources[k], target});
            verified++;
          }
          continue;
        }
        const location = await align(sources[k], id);
        if (!location) continue;
        const description = describe(sources[k]);
        if (!description) continue;
        ids.push(id);
        segments.push(location);
        targets.push(description);
        verifiedSources.push(sources[k]);
        verified++;
      }
      const bothVerified = ids.length === coreIds.length;
      if (!ids.length || (!analysis && !bothVerified)) return unavailable("The local recognizer could not confirm enough words in both prompted readings.");
      async function measure(mix) {
        const descriptions = [];
        let cost = 0;
        for (const [k, id] of ids.entries()) {
          const audio = await renderText(ACCENT_PROMPTS[id], publicSettings({mix}), "reference", {});
          try {
            const description = describe(audio);
            if (!description) throw new Error("Public voice calibration failed");
            descriptions.push(description);
            cost += fitCost(targets[k], description);
          } finally { audio.samples.fill(0); }
        }
        return {mix,cost,descriptions};
      }
      const anchors = [];
      for (const mix of [0,0.5,1]) anchors.push(await measure(mix));
      let best = anchors.reduce((a,b) => a.cost < b.cost ? a : b);
      const candidate = proposedMixture(targets, anchors);
      if (!anchorOnly && candidate !== undefined) {
        const intermediate = await measure(candidate);
        if (intermediate.cost < best.cost) best = intermediate;
      }
      let report = null;
      if (analysis) {
        const parts = [];
        for (const [k,id] of ids.entries()) {
          parts.push(await analyzeAccent(verifiedSources[k], id, {segments:segments[k], align,
            render:(prompt, accent) => renderText(ACCENT_PROMPTS[prompt], publicSettings({mix:best.mix}), "reference", accent)}));
        }
        report = combineAccentReadings(parts);
        if (!bothVerified) report.reason = "Only one prompted reading passed. " + report.reason;
        if (referenceClassifier) {
          const {classifyAccentReferences} = await import("./voice_accent_classifier.mjs");
          report.reference = await classifyAccentReferences(verifiedSources);
        }
      }
      if (!synthesis || !bothVerified) return result(null, report);
      const accent = {...report?.settings};
      if (extended && !details.length) {
        if (!comparison) return result(null, report);
        const standard = await fitAcoustics({ids, targets, references:best.descriptions, sources:verifiedSources,
          mixture:best.mix, accent, extended:false, comparison:false, prompts});
        return result(null, report, standard);
      }
      // Keep extra recordings out of acoustic and trained accent classification.
      // Only verified text can contribute matched reference measurements to the synthesizer.
      for (const detail of details) {
        const matched = await renderText(prompts[detail.id], publicSettings({mix:best.mix}), "reference", accent);
        try {
          const description = describe(matched);
          if (!description) throw new Error("Public voice calibration failed");
          best.descriptions.push(description);
        } finally { matched.samples.fill(0); }
        ids.push(detail.id);
        targets.push(detail.target);
        verifiedSources.push(detail.audio);
      }
      const fit = {ids, targets, references:best.descriptions, sources:verifiedSources,
        mixture:best.mix, accent, extended, comparison, prompts};
      const profile = await fitAcoustics(fit);
      if (!comparison) return result(profile, report);
      try {
        const standard = await fitAcoustics({...fit, extended:false, comparison:false,
          ids:ids.slice(0,2), targets:targets.slice(0,2), references:best.descriptions.slice(0,2),
          sources:verifiedSources.slice(0,2)}, profiles.get(profile).converter?.standard);
        profiles.get(profile).partner = standard;
        profiles.get(standard).partner = profile;
        return result(profile, report, standard);
      } catch (error) {
        revoke(profile);
        await Promise.all([...closing]);
        throw error;
      }
    } finally {
      for (const source of sources) source?.samples.fill(0);
      for (const target of targets) target.shape.fill(0);
      for (const detail of details) detail.target.shape.fill(0);
    }
  }

  function revoke(profile) {
    const state = profiles.get(profile);
    if (!state) return false;
    profiles.delete(profile);
    if (state.partner) revoke(state.partner);
    clearResponse(state.response);
    if (state.converter || state.pitchEngine) {
      // Revoke access now. The native acoustic session must finish an in-flight run before release.
      const releasePitch = Promise.resolve(state.pendingRender).catch(() => {}).then(() => state.pitchEngine?.close());
      const stop = Promise.all([state.converter?.close(),releasePitch]);
      closing.add(stop);
      stop.then(() => closing.delete(stop), () => { /* close() reports any shutdown failure. */ });
      stop.catch(() => {});
    }
    return true;
  }

  return Object.freeze({
    fitVoice: async (audio, purposes, id) => run(() => fit(audio, purposes, id)),
    synthesize: async (profile, id) => run(async () => {
      if (typeof id !== "string" || !Object.hasOwn(PHRASES, id) || !profiles.has(profile)) {
        throw new Error("Invalid profile or script");
      }
      const result = await render(id, profiles.get(profile));
      if (profiles.has(profile)) return result;
      result.samples.fill(0);
      throw new Error("Voice profile was revoked");
    }),
    renderPublic: async (id, settings) => run(() => render(id, publicSettings(settings))),
    fitReadings: async (readings, purposes) => run(() => fitReadings(readings, purposes)),
    fitComparison: async (readings, purposes) => run(() => fitReadings(readings, purposes, true)),
    renderPublicText: async (input, controls = {}) => run(() => {
      const text = validatePracticeText(input);
      const {accent = {}, ...settings} = controls;
      if (!accent || typeof accent !== "object" || Array.isArray(accent) || Object.keys(accent).some(key =>
        key === "rhoticity" ? !["r_present","r_absent"].includes(accent[key]) :
        key === "bath" ? !["short_a","broad_a"].includes(accent[key]) : true)) throw new Error("Unsupported pronunciation option");
      return renderText(text, publicSettings(settings), "challenge", accent);
    }),
    synthesizeText: async (profile, input, options = {}) => run(async () => {
      const text = validatePracticeText(input);
      const state = profiles.get(profile);
      if (!state?.response || !options || typeof options !== "object" || Array.isArray(options) ||
          Object.keys(options).some(key => !["neuralTone","referenceFilter","wordRepair"].includes(key) || typeof options[key] !== "boolean") ||
          (options.wordRepair && !state.extended)) {
        throw new Error("Invalid practice synthesis request");
      }
      const active = () => profiles.has(profile);
      const renderConditioned = async speed => {
        if (!active()) throw new Error("Voice profile was revoked");
        state.pendingRender = renderText(text, {...state, speed}, "challenge", state.accent, state.pitchEngine);
        let audio;
        try {
          audio = await state.pendingRender;
          if (!active()) throw new Error("Voice profile was revoked");
          if (options.referenceFilter !== false) audio = applyResponse(audio, state.response);
          if (state.converter && options.neuralTone !== false) {
            const converted = await state.converter.convert(audio);
            audio.samples.fill(0);
            audio = converted;
          }
          if (!active()) throw new Error("Voice profile was revoked");
          return audio;
        } catch (error) { audio?.samples.fill(0); throw error; }
        finally { state.pendingRender = null; }
      };
      const audio = await renderConditioned(state.speed);
      const slower = Math.max(0.55, 0.88 * state.speed);
      if (!options.wordRepair || slower === state.speed) return audio;
      return preservePracticeWords(text, audio, () => renderConditioned(slower),
        clip => recognize(clip, recognition.decodeTranscript), active);
    }),
    revoke,
    async close() {
      if (busy) throw new Error("Speech model is busy");
      if (closed) return;
      closed = true;
      for (const profile of profiles.keys()) revoke(profile);
      templates.clear();
      await Promise.all([asr.release(), ...closing, ...Array.from(sessions.values(), session => session.close())]);
      sessions.clear();
    },
  });
}
