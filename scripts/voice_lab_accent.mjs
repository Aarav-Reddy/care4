// These independent sound contrasts describe a reading, without identifying a speaker.
export const ACCENT_PROMPTS = Object.freeze({
  soundcheck: "The last task needs more care.",
  soundcheck2: "Please ask for more time after class.",
});

const features = [
  {id: "rhoticity", label: "R sound after a vowel", base: "r_present", alternate: "r_absent",
    windows: {more: [0.30, 0.95], care: [0.32, 0.95], for: [0.32, 0.95]}},
  {id: "bath", label: "Vowel in the BATH word set", base: "short_a", alternate: "broad_a",
    windows: {last: [0.12, 0.65], task: [0.16, 0.69], ask: [0.05, 0.58],
      after: [0, 0.42], class: [0.18, 0.71]}},
];
const bathWords = new Set(
  ("after afternoon afterwards ask asked asking asks answer answered answering answers " +
    "bath baths bathroom basket baskets branch branches can't cast casting casts chance chances " +
    "class classes dance danced dances dancing fast faster fastest glass glasses grass half halves " +
    "last lasted lasting lasts laugh laughed laughing laughs mask masks master masters pass passed " +
    "passes passing past path paths pathway pathways staff staffed staffroom task tasked tasks").split(" ")
);
// Only words in the contrastive lexical set change /æ/. Onset R and linking R stay in context.
export function applyAccentPhones(word, phones, settings = {}, nextWordPhones = "") {
  let result = phones;
  if (settings?.bath === "broad_a" && bathWords.has(word.toLowerCase())) {
    result = result.replace("æ", "ɑː");
  }
  if (settings?.rhoticity !== "r_absent") return result;
  const vowels = "æɑɒɔɛɜəɐɪiʊuʌaeyɚɝo";
  const consonantAhead = (suffix) => {
    const next = suffix.replace(/^[ˈˌː]+/u, "");
    return !next || !vowels.includes(next[0]);
  };
  // Next-word context applies only to a word-final sound.
  result = result.replace(/[ɚɝ]/gu, (phone, offset, source) => {
    const tail = source.slice(offset + 1) || nextWordPhones;
    if (!consonantAhead(tail)) return phone;
    return phone === "ɝ" ? "ɜː" : "ə";
  });
  return result.replace(/([ɑɔɛɪʊə])ɹ/gu, (pair, vowel, offset, source) => {
    const tail = source.slice(offset + pair.length) || nextWordPhones;
    if (!consonantAhead(tail)) return pair;
    // NEAR, SQUARE and CURE use centering diphthongs; NORTH and START lengthen.
    if (vowel === "ɪ" || vowel === "ɛ" || vowel === "ʊ") return vowel + "ə";
    return vowel === "ə" ? vowel : vowel + "ː";
  });
}

const tokens = ["", "", "", "", " ", ..."etaonihsrdlumwcfgypbvk'xjqz"];

function oneLetterApart(a, b) {
  if (Math.min(a.length, b.length) < 3 || Math.abs(a.length - b.length) > 1) return false;
  let i = 0, j = 0, edits = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { i++; j++; continue; }
    if (++edits > 1) return false;
    if (a.length >= b.length) i++;
    if (b.length >= a.length) j++;
  }
  return edits + a.length - i + b.length - j === 1;
}

function sameTestConsonants(expected, heard) {
  // These BATH words are the only slots where a narrow vowel spelling variation can supply evidence.
  if (!Object.hasOwn(features[1].windows, expected) || heard.length < 3 || Math.abs(heard.length - expected.length) > 1) return false;
  if (!/^[a-z]+$/.test(heard) || !oneLetterApart(expected, heard)) return false;
  const consonants = word => word.replace(/[aeiou]/gu, "");
  return consonants(expected) === consonants(heard);
}

// The synthesizer supplies exact input text. A Viterbi path through the known
// CTC labels locates words when accented speech changes the greedy transcript.
// This path is available only to the internally generated comparison waveforms.
function forceReferenceWords(expected, scores, frameCount) {
  const labels = [0], wordIndex = [-1];
  for (let i = 0; i < expected.length; i++) {
    if (i) { labels.push(4, 0); wordIndex.push(-1, -1); }
    for (const letter of expected[i]) {
      labels.push(tokens.indexOf(letter), 0);
      wordIndex.push(i, -1);
    }
  }
  const width = labels.length;
  let previous = new Float64Array(width).fill(-Infinity), current = new Float64Array(width);
  previous[0] = 0;
  const back = new Uint8Array(width * frameCount);
  for (let t = 0; t < frameCount; t++) {
    for (let state = 0; state < width; state++) {
      let parent = state;
      if (state && previous[state - 1] > previous[parent]) parent = state - 1;
      if (state > 1 && labels[state] && labels[state] !== labels[state - 2] && previous[state - 2] > previous[parent]) parent = state - 2;
      current[state] = previous[parent] + scores[t * 32 + labels[state]];
      back[t * width + state] = state - parent;
    }
    [current, previous] = [previous, current];
  }
  let state = previous[width - 1] > previous[width - 2] ? width - 1 : width - 2;
  if (!Number.isFinite(previous[state])) return null;
  const words = expected.map(text => ({text, first: frameCount, last: -1}));
  for (let t = frameCount - 1; t >= 0; t--) {
    const word = words[wordIndex[state]];
    if (word) {
      word.first = Math.min(word.first, t);
      word.last = Math.max(word.last, t);
    }
    state -= back[t * width + state];
  }
  return words.every(w => w.first <= w.last) ? words : null;
}

export function alignAccentWords(audio, logits, id, {reference = false} = {}) {
  if (!Object.hasOwn(ACCENT_PROMPTS, id)) throw new Error("Unknown pronunciation reading");
  const frames = logits?.dims?.[1];
  const scores = logits?.data;
  if (logits?.dims?.length !== 3 || logits.dims[0] !== 1 || logits.dims[2] !== 32 ||
      !Number.isInteger(frames) || frames < 1 || frames > 600 ||
      !(scores instanceof Float32Array) || scores.length !== frames * 32 ||
      !(audio?.samples instanceof Float32Array) || !Number.isInteger(audio.sampleRate) ||
      audio.sampleRate < 8000 || audio.sampleRate > 48000 || audio.samples.length > 6 * audio.sampleRate) {
    throw new Error("Invalid pronunciation alignment");
  }
  let words = [];
  let word = null;
  let previous = -1;
  for (let frame = 0; frame < frames; frame++) {
    const start = frame * 32;
    let best = 0;
    for (let i = 0; i < 32; i++) {
      if (!Number.isFinite(scores[start + i])) throw new Error("Invalid recognition score");
      if (scores[start + i] > scores[start + best]) best = i;
    }
    if (best === 4) word = null;
    if (best > 4) {
      if (!word) {
        word = {text: "", first: frame, last: frame};
        words.push(word);
      }
      if (best !== previous) word.text += tokens[best];
      word.last = frame;
    }
    previous = best;
  }
  const expected = ACCENT_PROMPTS[id].toLowerCase().match(/[a-z]+/g);
  if (reference && (words.length !== expected.length || words.some((w, i) => w.text !== expected[i]))) {
    const forced = forceReferenceWords(expected, scores, frames);
    if (!forced) return null;
    words = forced;
  }
  if (words.length !== expected.length) return null;
  const mismatches = words.map((w, i) => ({wanted: expected[i], heard: w.text})).filter(pair => pair.wanted !== pair.heard);
  if (mismatches.some(w => ["no", "not", "never", "cannot", "don't"].includes(w.heard))) return null;
  const onlyVowels = mismatches.every(w => sameTestConsonants(w.wanted, w.heard));
  if (mismatches.length > (onlyVowels ? 2 : 1) ||
      mismatches.some(w => !oneLetterApart(w.wanted, w.heard))) return null;
  // Wav2Vec2 has a 20 ms encoder stride with its first receptive field centered at 12.5 ms.
  const boundary = (a, b) => Math.min(audio.samples.length, Math.max(0,
    Math.round(audio.sampleRate * (0.0125 + 0.01 * (a + b)))));
  return words.flatMap((w, i) => {
    const exact = w.text === expected[i];
    // An ordinary spelling mismatch yields no evidence for that word. A vowel-only match is explicitly marked.
    if (!exact && !sameTestConsonants(expected[i], w.text)) return [];
    const start = i ? boundary(words[i - 1].last, w.first) : boundary(w.first - 4, w.first - 4);
    const end = i + 1 < words.length ? boundary(w.last, words[i + 1].first) : boundary(w.last + 6, w.last + 6);
    return [{word: expected[i], index: i, alignment: exact ? "exact" : "vowel_spelling",
      sampleRate: audio.sampleRate, samples: audio.samples.subarray(start, end)}];
  });
}

// A 32 ms log-Mel frame represents the resonances and their time course.
// Fixed filter weights and a small deterministic Fourier transform work offline.
const size = 256;
const window = Float64Array.from({length: size}, (_, i) => 0.54 - 0.46 * Math.cos(2 * Math.PI * i / (size - 1)));
const cos = Float64Array.from({length: size / 2}, (_, i) => Math.cos(2 * Math.PI * i / size));
const sin = Float64Array.from({length: size / 2}, (_, i) => -Math.sin(2 * Math.PI * i / size));
const edges = Array.from({length: 26}, (_, i) => 700 * ((1 + 3750 / 700) ** (i / 25) - 1));
const filters = edges.slice(1, -1).map((middle, i) => {
  const lower = edges[i], upper = edges[i + 2];
  const weights = [];
  for (let bin = 1; bin < size / 2; bin++) {
    const hz = bin * 8000 / size;
    if (hz <= lower || hz >= upper) continue;
    weights.push([bin, hz < middle ? (hz - lower) / (middle - lower) : (upper - hz) / (upper - middle)]);
  }
  return weights;
});
const basis = Array.from({length: 10}, (_, k) => filters.map((_, i) =>
  Math.cos(Math.PI * (k + 1) * (i + 0.5) / filters.length) / filters.length));

function spectrum(frame) {
  const real = Float64Array.from(frame, (v, i) => v * window[i]);
  const imag = new Float64Array(size);
  for (let i = 1, j = 0; i < size; i++) {
    let bit = size >> 1;
    while (j & bit) { j ^= bit; bit >>= 1; }
    j ^= bit;
    if (i < j) [real[i], real[j]] = [real[j], real[i]];
  }
  for (let width = 2; width <= size; width *= 2) {
    for (let i = 0; i < size; i += width) {
      for (let j = 0; j < width / 2; j++) {
        const a = i + j, b = a + width / 2, k = j * size / width;
        const re = cos[k] * real[b] - sin[k] * imag[b];
        const im = cos[k] * imag[b] + sin[k] * real[b];
        real[b] = real[a] - re;
        imag[b] = imag[a] - im;
        real[a] += re;
        imag[a] += im;
      }
    }
  }
  const power = real.subarray(0, size / 2).map((re, i) => re * re + imag[i] * imag[i]);
  const bands = filters.map(weights => Math.log(1e-9 + weights.reduce((sum, [bin, w]) => sum + w * power[bin], 0)));
  return basis.map(row => row.reduce((sum, value, i) => sum + value * bands[i], 0));
}

function describeWord({samples, sampleRate}) {
  const ratio = sampleRate / 8000;
  const down = new Float64Array(Math.floor(samples.length / ratio));
  // Average within each input interval before reducing its sample rate.
  for (let i = 0; i < down.length; i++) {
    const a = i * ratio, b = (i + 1) * ratio;
    for (let j = Math.floor(a); j < b && j < samples.length; j++) {
      down[i] += samples[j] * (Math.min(b, j + 1) - Math.max(a, j)) / ratio;
    }
  }
  const slices = [];
  let peak = 0;
  for (let i = 0; i + size <= down.length; i += 80) {
    const frame = down.subarray(i, i + size);
    const power = frame.reduce((sum, v) => sum + v * v, 0) / size;
    peak = Math.max(peak, power);
    slices.push({frame, power});
  }
  try {
    const limit = Math.max(1e-6, peak * 0.015);
    const first = slices.findIndex(x => x.power >= limit);
    const last = slices.findLastIndex(x => x.power >= limit);
    if (first < 0 || last - first < 4) return null;
    return Array.from({length: 16}, (_, i) => spectrum(slices[Math.round(first + (last - first) * i / 15)].frame));
  } finally { down.fill(0); }
}

function acousticReading(segments) {
  if (!segments) return null;
  return new Map(segments.map(s => [s.word, describeWord(s)]));
}

function clearReading(reading) {
  if (!reading) return;
  for (const frames of reading.values()) {
    if (frames) for (const frame of frames) frame.fill(0);
  }
  reading.clear();
}

function distance(a, b, start, end) {
  // Allow a one-window shift in either direction. Average both directions so neither template wins by compression.
  function oneWay(left, right) {
    let total = 0;
    for (let i = start; i < end; i++) {
      let best = Infinity;
      for (let j = Math.max(start, i - 1); j <= Math.min(end - 1, i + 1); j++) {
        let squared = 0;
        for (let k = 0; k < left[i].length; k++) squared += (left[i][k] - right[j][k]) ** 2;
        best = Math.min(best, squared / left[i].length);
      }
      total += best;
    }
    return total / (end - start);
  }
  return Math.sqrt((oneWay(a, b) + oneWay(b, a)) / 2);
}

function wordVote(observed, plain, alternate, feature, [from, to]) {
  if (!observed || !plain || !alternate) return null;
  const first = Math.floor(from * observed.length);
  const end = Math.ceil(to * observed.length);
  const separation = distance(plain, alternate, first, end);
  if (separation < 0.07) return null;
  function compare(start, stop) {
    const base = distance(observed, plain, start, stop);
    const other = distance(observed, alternate, start, stop);
    // Reject unfamiliar sounds and small differences. This margin has no probabilistic interpretation.
    if (Math.min(base, other) > 0.6 || Math.abs(base - other) < Math.max(0.012, 0.10 * Math.max(base, other))) return null;
    return base < other ? feature.base : feature.alternate;
  }
  const nucleus = compare(first, end);
  return nucleus && compare(0, observed.length) === nucleus ? nucleus : null;
}

export function combineAccentReadings(reports) {
  const settings = {};
  const output = features.map(feature => {
    const words = reports.flatMap(report => report.features.find(item => item.id === feature.id)?.words ?? []);
    // A repeated lexical item gets a single vote. Distinct readings of it must agree.
    const byWord = new Map();
    for (const {word, decision} of words) {
      if (!byWord.has(word)) byWord.set(word, new Set());
      if (decision !== null) byWord.get(word).add(decision);
    }
    const votes = Array.from(byWord.values(), choices => choices.size === 1 ? [...choices][0] : null);
    const base = votes.filter(v => v === feature.base).length;
    const other = votes.filter(v => v === feature.alternate).length;
    const decision = base >= 2 && base >= other + 2 ? feature.base :
      other >= 2 && other >= base + 2 ? feature.alternate : null;
    if (decision) settings[feature.id] = decision;
    return {id: feature.id, label: feature.label, decision, words};
  });
  const count = Object.keys(settings).length;
  return {status: count ? "match" : "uncertain", feature: "Pronunciation across prompted words",
    match: count ? Object.values(settings).join(", ") : null,
    reason: count ? "At least two distinct words supported each reported pattern." :
      "The sound comparisons did not agree across enough distinct words.",
    features: output, settings};
}

export async function analyzeAccent(audio, id, {align, render, segments}) {
  if (!Object.hasOwn(ACCENT_PROMPTS, id)) throw new Error("Unknown pronunciation reading");
  const prompt = ACCENT_PROMPTS[id];
  const words = prompt.toLowerCase().match(/[a-z]+/g);
  const positioned = segments === undefined ? await align(audio, id) : segments;
  const observed = acousticReading(positioned);
  async function reference(settings) {
    if (!observed) return null;
    const sample = await render(id, settings);
    try { return acousticReading(await align(sample, id, {reference: true})); }
    finally { sample.samples.fill(0); }
  }
  let plain;
  try {
    plain = await reference({});
    const results = [];
    for (const feature of features) {
      const changed = plain ? await reference({[feature.id]: feature.alternate}) : null;
      try {
        const evidence = words.filter(word => Object.hasOwn(feature.windows, word)).map(word => ({
          word, alignment: positioned?.find(s => s.word === word)?.alignment ?? "unconfirmed",
          decision: wordVote(observed?.get(word), plain?.get(word), changed?.get(word), feature, feature.windows[word]),
        }));
        results.push({id: feature.id, words: evidence});
      } finally { clearReading(changed); }
    }
    return combineAccentReadings([{features: results}]);
  } finally {
    clearReading(plain);
    clearReading(observed);
  }
}
