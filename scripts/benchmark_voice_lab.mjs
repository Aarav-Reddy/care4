// Local, synthetic-only evaluation. Report aggregate scores and fixed fixture labels.
import assert from "node:assert/strict";
import { performance } from "node:perf_hooks";
import path from "node:path";
import { pathToFileURL } from "node:url";
import smoke from "./voice_smoke_worker.js";

const seed = 741921;
const words = { more: ["plain", "non_rhotic"], after: ["plain", "broad_a"] };
const mean = (values) => values.length ? values.reduce((a, b) => a + b, 0) / values.length : null;
const median = (values) => {
  const sorted = values.toSorted((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length ? (sorted[mid] + sorted[(sorted.length - 1) >> 1]) / 2 : null;
};
function randomGenerator(initial) {
  let state = initial >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 4294967296;
  };
}
function shuffle(values, random) {
  const mixed = [...values];
  for (let i = mixed.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1));
    [mixed[i], mixed[j]] = [mixed[j], mixed[i]];
  }
  return mixed;
}

// Resample from the synthesizer's 24 kHz to the recognition model's 16 kHz.
const taps = [0, 0.5].map((fraction) => Float64Array.from({ length: 25 }, (_, i) => {
  const difference = fraction - (i - 12);
  const angle = difference * Math.PI * 2 / 3;
  const sinc = angle === 0 ? 1 : Math.sin(angle) / angle;
  return sinc * (0.5 + 0.5 * Math.cos(Math.PI * difference / 13));
}));
export function resample(audio) {
  assert.equal(audio.sampleRate, 24000);
  const result = new Float32Array(Math.floor(audio.samples.length * 2 / 3));
  for (let i = 0; i < result.length; i++) {
    const start = Math.floor(i * 1.5) - 12;
    const kernel = taps[i % 2];
    let sum = 0;
    let norm = 0;
    for (let j = Math.max(0, -start); j < Math.min(25, audio.samples.length - start); j++) {
      sum += kernel[j] * audio.samples[start + j];
      norm += kernel[j];
    }
    result[i] = Math.max(-1, Math.min(1, sum / norm));
  }
  audio.samples.fill(0);
  return result;
}

// This evaluator uses no fitting code, model parameters or candidate labels.
// Estimates are computed on 16 kHz audio. Pitch uses normalized autocorrelation.
function pitch(frame, power) {
  const correlations = [];
  // Every second sample gives an 8 kHz working rate.
  for (let lag = 0; lag <= 108; lag++) {
    let cross = 0;
    let left = 0;
    let right = 0;
    for (let i = 0; i < 200; i++) {
      const a = frame[i * 2];
      const b = frame[(i + lag) * 2];
      cross += a * b;
      left += a * a;
      right += b * b;
    }
    correlations.push(cross / Math.max(1e-12, Math.sqrt(left * right)));
  }
  if (power < 1e-7) return null;
  const ceiling = Math.max(...correlations.slice(20));
  if (ceiling < 0.66) return null;
  for (let lag = 20; lag < 108; lag++) {
    const center = correlations[lag];
    if (center < ceiling * 0.94 || center <= correlations[lag - 1] || center < correlations[lag + 1]) continue;
    const slope = (correlations[lag - 1] - correlations[lag + 1]) / 2;
    const curvature = correlations[lag - 1] - 2 * center + correlations[lag + 1];
    return 8000 / (lag + (curvature === 0 ? 0 : slope / curvature));
  }
  return null;
}

// Estimate the spectral envelope through 16th-order linear prediction.
// Sample its gain at 32 frequencies. Center each frame in dB for level invariance.
const order = 16;
const centers = Array.from({ length: 32 }, (_, i) => 250 * 25 ** (i / 31));
const basis = centers.map((frequency) => Array.from({ length: order }, (_, k) => {
  const angle = (k + 1) * 2 * Math.PI * frequency / 16000;
  return [Math.cos(angle), Math.sin(angle)];
}));
const window = Float64Array.from({ length: 640 }, (_, i) => 0.54 - 0.46 * Math.cos(2 * Math.PI * i / 639));
function envelope(frame) {
  const samples = Float64Array.from(frame, (v, i) => (v - 0.97 * (frame[i - 1] || 0)) * window[i]);
  const correlation = Array.from({ length: order + 1 }, (_, lag) => {
    let value = 0;
    for (let i = lag; i < samples.length; i++) value += samples[i] * samples[i - lag];
    return value;
  });
  let coefficients = Float64Array.of(1);
  let error = correlation[0] * 1.000001;
  for (let k = 1; k <= order; k++) {
    let residual = correlation[k];
    for (let j = 1; j < k; j++) residual += coefficients[j] * correlation[k - j];
    const reflection = Math.max(-0.999, Math.min(0.999, -residual / Math.max(error, 1e-15)));
    const next = new Float64Array(k + 1);
    next[0] = 1;
    next[k] = reflection;
    for (let j = 1; j < k; j++) next[j] = coefficients[j] + reflection * coefficients[k - j];
    coefficients = next;
    error *= 1 - reflection * reflection;
  }
  const gains = basis.map((terms) => {
    let real = 1;
    let imaginary = 0;
    for (let i = 0; i < terms.length; i++) {
      real += coefficients[i + 1] * terms[i][0];
      imaginary += coefficients[i + 1] * terms[i][1];
    }
    return -10 * Math.log10(Math.max(1e-12, real * real + imaginary * imaginary));
  });
  const average = mean(gains);
  return gains.map((v) => v - average);
}

export function describe(samples) {
  const frames = [];
  let peak = 0;
  for (let i = 0; i + 640 <= samples.length; i += 320) {
    const clip = samples.subarray(i, i + 640);
    let sum = 0;
    for (const v of clip) sum += v * v;
    const power = sum / clip.length;
    peak = Math.max(power, peak);
    frames.push({ power, clip });
  }
  const sum = Array(centers.length).fill(0);
  const voiced = [];
  let active = 0;
  for (const { power, clip } of frames) {
    if (power < Math.max(1e-7, peak * 0.0025)) continue;
    const shape = envelope(clip);
    shape.forEach((v, i) => { sum[i] += v; });
    const hz = pitch(clip, power);
    if (hz !== null) voiced.push(hz);
    active++;
  }
  assert.ok(active > 0, "No speech frames in held-out output");
  // Compare pitch movement in eight equal parts of the sequence of voiced frames.
  const pitchHz = median(voiced);
  const contour = voiced.length < 16 ? null : Array.from({length:8}, (_, i) => {
    const values = voiced.slice(Math.floor(i*voiced.length/8), Math.floor((i+1)*voiced.length/8));
    return 12*Math.log2(median(values)/pitchHz);
  });
  return { envelope: sum.map((v) => v / active), pitchHz, contour, seconds: samples.length / 16000 };
}
export function distances(reference, output) {
  const envelopeDb = Math.sqrt(mean(reference.envelope.map((v, i) => (v - output.envelope[i]) ** 2)));
  const pitchSemitones = reference.pitchHz && output.pitchHz
    ? Math.abs(12 * Math.log2(output.pitchHz / reference.pitchHz)) : null;
  const contourSemitones = reference.contour && output.contour ?
    mean(reference.contour.map((v, i) => Math.abs(v - output.contour[i]))) : null;
  return { envelopeDb, pitchSemitones, contourSemitones, durationMs: Math.abs(reference.seconds - output.seconds) * 1000 };
}
export function wordErrors(expected, actual) {
  const wordsIn = (s) => s.toLowerCase().match(/[a-z]+(?:'[a-z]+)*/g) || [];
  const target = wordsIn(expected);
  const heard = wordsIn(actual);
  let prev = Array.from({ length: heard.length + 1 }, (_, i) => i);
  for (let i = 0; i < target.length; i++) {
    const cur = [i + 1];
    for (let j = 0; j < heard.length; j++) {
      cur.push(Math.min(cur[j] + 1, prev[j + 1] + 1, prev[j] + Number(target[i] !== heard[j])));
    }
    prev = cur;
  }
  return { errors: prev[heard.length], words: target.length };
}
function noise(length, random) {
  return Float32Array.from({ length }, () => (random() * 2 - 1) * 0.13);
}
function addNoise(clean, random, snrDb) {
  const dirty = noise(clean.samples.length, random);
  let signalPower = 0;
  let noisePower = 0;
  for (let i = 0; i < dirty.length; i++) {
    signalPower += clean.samples[i] ** 2;
    noisePower += dirty[i] ** 2;
  }
  const scale = Math.sqrt(signalPower / (noisePower * 10 ** (snrDb / 10)));
  for (let i = 0; i < dirty.length; i++) dirty[i] = Math.max(-1, Math.min(1, clean.samples[i] + scale * dirty[i]));
  clean.samples.fill(0);
  return { samples: dirty, sampleRate: 24000 };
}
const elapsed = (start) => performance.now() - start;
function pairedSummary(rows, baseline = "stock") {
  const result = {};
  for (const key of ["envelopeDb", "pitchSemitones", "durationMs"]) {
    const scored = rows.filter((row) => row[baseline] && row.fitted && row[baseline][key] !== null && row.fitted[key] !== null);
    result[key] = {
      pairs: scored.length,
      [baseline + "Mean"]: mean(scored.map((r) => r[baseline][key])),
      fittedMean: mean(scored.map((r) => r.fitted[key])),
      fittedCloser: scored.filter((r) => r.fitted[key] < r[baseline][key]).length,
      ties: scored.filter((r) => r.fitted[key] === r[baseline][key]).length,
    };
  }
  return result;
}
async function recognize(utterances, phrases, random) {
  const all = {};
  const paired = {};
  const parts = ["model-1.bin", "model-2.bin", "model-3.bin"].map((name) =>
    [name, path.join(smoke.assets, "wav2vec2-base-960h", "q4-" + name)]);
  await smoke.withWorker("asr-worker.js", parts, async (send) => {
    for (const item of shuffle(utterances, random)) {
      const reply = await send({ samples: item.samples, sampleRate: 16000 });
      const { words, errors } = wordErrors(phrases[item.phrase], reply?.text || "");
      for (const group of item.paired ? [all, paired] : [all]) {
        const row = group[item.kind] ??= { clips: 0, words: 0, wordErrors: 0, exactClips: 0, abstentions: 0 };
        row.clips++;
        row.words += words;
        row.wordErrors += errors;
        row.exactClips += Number(errors === 0);
        row.abstentions += Number(!reply?.text);
      }
      item.samples.fill(0);
    }
  });
  return { all, paired };
}

async function run() {
  const mode = process.argv[2] ?? "--continuous";
  assert.ok(["--continuous", "--anchor-only", "--compare-anchors"].includes(mode) && process.argv.length <= 3, "Unknown benchmark option");
  const { createVoiceLabModel, PHRASES } = await import("./voice_lab_model.mjs");
  const start = performance.now();
  const random = randomGenerator(seed);
  const model = await createVoiceLabModel({ anchorOnly: mode === "--anchor-only" });
  const anchorModel = mode === "--compare-anchors" ? await createVoiceLabModel({ anchorOnly: true }) : null;
  const loadMs = elapsed(start);
  const rows = [];
  const recognition = [];
  const probes = [];
  const matrix = {};
  const pitchCalibration = [];
  const fitMs = [];
  let synthesisMs = 0;
  let fittedSeconds = 0;
  const pending = [];
  async function generateFixtures() {
    // Enrollment uses one fixed prompt. Held-out sentences never enter the fitter.
    // All target mixes lie between the model's available 0, 0.5, and 1 anchors.
    const conditions = [];
    for (const mix of [0.21, 0.79]) {
      for (const [word, variants] of Object.entries(words)) {
        for (const variant of variants) conditions.push({ mix, word, variant, pitchSemitones: 0 });
      }
    }
    for (const pitchSemitones of [-3, 3]) {
      for (const variant of ["plain", "non_rhotic"]) {
        conditions.push({ mix: 0.79, word: "more", variant, pitchSemitones });
      }
    }
    for (const { mix, word, variant, pitchSemitones } of shuffle(conditions, random)) {
      const parameters = { mix, variant, pitchSemitones };
      const enrollment = await model.renderPublic(word, parameters);
      const anchorEnrollment = anchorModel ? { sampleRate: enrollment.sampleRate, samples: enrollment.samples.slice() } : null;
      const begin = performance.now();
      const { analysis, profile } = await model.fitVoice(enrollment, { analysis: true, synthesis: true }, word);
      fitMs.push(elapsed(begin));
      enrollment.samples.fill(0);
      let anchorProfile = null;
      if (anchorModel) {
        try {
          const anchorFit = await anchorModel.fitVoice(anchorEnrollment, { analysis: true, synthesis: true }, word);
          anchorProfile = anchorFit.profile;
        } finally { anchorEnrollment.samples.fill(0); }
      }
      const prediction = analysis?.match || "abstain";
      const predictions = matrix[word + "/" + variant] ??= {};
      predictions[prediction] = (predictions[prediction] || 0) + 1;
      try {
        for (const phrase of ["wait", word === "after" ? "task" : "time"]) {
          const scores = {};
          const candidates = ["target", "stock"];
          if (profile) candidates.push("fitted");
          if (anchorProfile) candidates.push("anchors");
          // Random order hides the mapping from the signal-only scoring functions.
          for (const kind of shuffle(candidates, random)) {
            let audio;
            if (kind === "fitted") {
              const beginSynthesis = performance.now();
              audio = await model.synthesize(profile, phrase);
              synthesisMs += elapsed(beginSynthesis);
              fittedSeconds += audio.samples.length / audio.sampleRate;
            } else if (kind === "anchors") {
              audio = await anchorModel.synthesize(anchorProfile, phrase);
            } else {
              const raw = kind === "target" ? parameters : { mix: 0, variant: "plain", pitchSemitones: 0 };
              audio = await model.renderPublic(phrase, raw);
            }
            const samples = resample(audio);
            pending.push(samples);
            scores[kind] = describe(samples);
            recognition.push({ kind, phrase, samples, paired: Boolean(profile && (!anchorModel || anchorProfile)) });
          }
          rows.push({ mix, word, variant, pitchSemitones, phrase, profile: Boolean(profile),
            expected: variant, prediction, analysisReason: analysis?.reason, stock: distances(scores.target, scores.stock),
            anchors: anchorProfile ? distances(scores.target, scores.anchors) : null,
            fitted: profile ? distances(scores.target, scores.fitted) : null });
        }
      } finally {
        if (profile) model.revoke(profile);
        if (anchorProfile) anchorModel.revoke(anchorProfile);
      }
      if (fitMs.length % 4 === 0) {
        process.stderr.write(`Evaluated ${fitMs.length}/${conditions.length} enrollment cases.\n`);
      }
    }
    // Same text, same conditioning vector and same rate. Only the F0 head changes.
    for (const phrase of ["wait", "time", "task"]) {
      const values = {};
      for (const pitchSemitones of shuffle([-3, 0, 3], random)) {
        const audio = await model.renderPublic(phrase, { mix: 0.5, variant: "plain", pitchSemitones });
        const samples = resample(audio);
        try { values[pitchSemitones] = describe(samples).pitchHz; } finally { samples.fill(0); }
      }
      const shift = (hz) => hz && values[0] ? 12 * Math.log2(hz / values[0]) : null;
      pitchCalibration.push({ phrase, medianVoicedHz: values, minus3Observed: shift(values[-3]), plus3Observed: shift(values[3]) });
    }
    for (const word of Object.keys(words)) {
      const variant = words[word][1];
      const other = word === "more" ? "after" : "more";
      for (const kind of ["silence", "noiseOnly", "wrongWord", "speechPlusNoise0dB"]) {
        let audio;
        if (kind === "silence") audio = { samples: new Float32Array(24000), sampleRate: 24000 };
        if (kind === "noiseOnly") audio = { samples: noise(24000, random), sampleRate: 24000 };
        if (kind === "wrongWord") audio = await model.renderPublic(other, { mix: 0.79, variant: "plain" });
        if (kind === "speechPlusNoise0dB") audio = addNoise(await model.renderPublic(word, { mix: 0.79, variant }), random, 0);
        try {
          const { analysis, profile } = await model.fitVoice(audio, { analysis: true, synthesis: true }, word);
          probes.push({ word, kind, expected: kind === "speechPlusNoise0dB" ? variant : "abstain",
            prediction: analysis?.match || "abstain", reason: analysis?.reason, profile: Boolean(profile) });
          if (profile) model.revoke(profile);
        } finally { audio.samples.fill(0); }
      }
    }
  }
  try {
    try { await generateFixtures(); } finally { await Promise.all([model.close(), anchorModel?.close()]); }
    const recognitionStart = performance.now();
    process.stderr.write(`Checking words in ${recognition.length} generated sentences.\n`);
    const asr = await recognize(recognition, PHRASES, random);
    const summary = {
      mode, fixtureSeed: seed, enrollmentCases: fitMs.length, matrix, probes, pitchCalibration,
      intendedHeldOutPairs: rows.length, acceptedHeldOutPairs: rows.filter((r) => r.profile).length,
      allPairs: pairedSummary(rows), plainTextWait: pairedSummary(rows.filter((r) => r.phrase === "wait")),
      changedPitchHead: pairedSummary(rows.filter((r) => r.pitchSemitones !== 0)), asr,
      ...(anchorModel ? { comparedToAnchors: pairedSummary(rows, "anchors") } : {}),
      timing: { loadMs, medianFitMs: median(fitMs), maxFitMs: Math.max(...fitMs), fittedAudioSeconds: fittedSeconds,
        synthesisMs, synthesisRealTimeFactor: fittedSeconds ? synthesisMs / (1000 * fittedSeconds) : null,
        asrMs: elapsed(recognitionStart), totalMs: elapsed(start) }, rows,
    };
    console.log(JSON.stringify(summary, (_, v) => typeof v === "number" ? Number(v.toFixed(4)) : v, 2));
  } finally {
    for (const samples of pending) samples.fill(0);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  run().catch((error) => { console.error(error); process.exitCode = 1; });
}
