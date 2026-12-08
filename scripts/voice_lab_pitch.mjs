import {createHash} from "node:crypto";

// TensorProto.raw_data offsets for the exact publisher checkpoint below.
// F0_proj is a 1x64x1 convolution with one bias. Both tensors use float32.
const baseHash = "f7b0afcbee92870b32b8e0276d855b954dc25470c9f051b376ac7eee537c76fc";
// Independently computed from the named tensors and little-endian float32 arithmetic.
const derivedHashes = new Map([
  [-3, "78f3d60ee80d82bf02073996a968845ef5ab2d01ea901fb4353b0f966b420630"],
  [0, baseHash],
  [3, "d08e5048952e4aa89be24abbe1160a504c5c1458c87e8859f1f8314578e6d95b"],
]);
const pitchHead = [
  {offset: 1684205, count: 64, name: "kmodel.predictor.F0_proj.weight"},
  {offset: 1684500, count: 1, name: "kmodel.predictor.F0_proj.bias"},
];

export function steerPitchHead(stock, semitones) {
  if (!(stock instanceof Uint8Array) || stock.length !== 24369971 ||
      !derivedHashes.has(semitones) ||
      createHash("sha256").update(stock).digest("hex") !== baseHash) {
    throw new Error("Unsupported pitch checkpoint or adjustment");
  }
  const copy = new Uint8Array(stock);
  const view = new DataView(copy.buffer);
  const gain = 2 ** (semitones / 12);
  for (const {offset, count} of pitchHead) {
    for (let i = offset; i < offset + count * 4; i += 4) {
      view.setFloat32(i, view.getFloat32(i, true) * gain, true);
    }
  }
  if (createHash("sha256").update(copy).digest("hex") !== derivedHashes.get(semitones)) {
    throw new Error("Unexpected derived pitch checkpoint");
  }
  return copy;
}

// These offsets locate the graph and the two random source nodes in the pinned ONNX.
// Add an ONNX AttributeProto of type FLOAT named "seed" to each source node.
// Independent seeds prevent using the calibration waveform as an evaluation example.
export function seedVoiceGenerator(checkpoint, role) {
  const seeds = role === "reference" ? [101, 211] : role === "challenge" ? [307, 401] : null;
  if (!seeds || !(checkpoint instanceof Uint8Array) || checkpoint.length !== 24369971 ||
      !Array.from(derivedHashes.values()).includes(createHash("sha256").update(checkpoint).digest("hex"))) {
    throw new Error("Unsupported generator or phase");
  }
  const nodes = [
    {tag: 528325, start: 528328, end: 528579}, // RandomUniformLike
    {tag: 548564, start: 548567, end: 548808}, // RandomNormalLike
  ];
  const growth = 16;
  const out = new Uint8Array(checkpoint.length + 2 * growth);
  let cursor = 0;
  let inserted = 0;
  function writeLength(offset, count, width) {
    for (let i = 0; i < width; i++) {
      out[offset + i] = count % 128 + (i + 1 < width ? 128 : 0);
      count = Math.floor(count / 128);
    }
    if (count) throw new Error("Unexpected ONNX size");
  }
  for (const [i, node] of nodes.entries()) {
    out.set(checkpoint.subarray(cursor, node.end), cursor + inserted);
    writeLength(node.tag + 1 + inserted, node.end - node.start + growth, 2);
    const attribute = Uint8Array.of(42, 14, 10, 4, 115, 101, 101, 100, 21, 0, 0, 0, 0, 160, 1, 1);
    new DataView(attribute.buffer).setFloat32(9, seeds[i], true);
    out.set(attribute, node.end + inserted);
    inserted += growth;
    cursor = node.end;
  }
  out.set(checkpoint.subarray(cursor), cursor + inserted);
  // ModelProto.graph starts at 29 and ends at 24369723 before insertion.
  writeLength(25, 24369723 - 29 + inserted, 4);
  return out;
}

// Private continuous intervention. The verified seed insertion adds 32 bytes before both named F0 tensors.
// Scaling both parts of this linear projection preserves its zero crossing.
export function fitPitchProjection(stock, semitones, role) {
  if (!Number.isFinite(semitones) || Math.abs(semitones) > 7 ||
      !(stock instanceof Uint8Array) || createHash("sha256").update(stock).digest("hex") !== baseHash) {
    throw new Error("Unsupported pitch fit");
  }
  const seeded = seedVoiceGenerator(stock, role);
  const shift = seeded.length - stock.length;
  if (shift !== 32) throw new Error("Unexpected model layout");
  const original = new DataView(stock.buffer, stock.byteOffset, stock.byteLength);
  const fitted = new DataView(seeded.buffer);
  const gain = 2 ** (semitones / 12);
  for (const {offset,count} of pitchHead) {
    for (let i = offset; i < offset + count * 4; i += 4) {
      fitted.setFloat32(i + shift, original.getFloat32(i, true) * gain, true);
    }
  }
  return seeded;
}

// Return a median fundamental frequency from periodic, audible frames.
// This statistic has no speaker identity or demographic interpretation.
export function estimatePitchHz(samples, sampleRate) {
  if (!(samples instanceof Float32Array) || !Number.isInteger(sampleRate) ||
      sampleRate < 8000 || sampleRate > 96000 || samples.length > sampleRate * 12 ||
      !samples.every(Number.isFinite)) return null;
  const stride = Math.max(1, Math.round(sampleRate / 6000));
  const rate = sampleRate / stride;
  const frame = Math.round(rate * 0.055);
  const hop = Math.round(rate * 0.020);
  const shortest = Math.floor(rate / 450);
  const longest = Math.ceil(rate / 65);
  const low = new Float32Array(Math.floor(samples.length / stride));
  for (let i = 0; i < low.length; i++) {
    let sum = 0;
    for (let j = i * stride; j < (i + 1) * stride; j++) sum += samples[j];
    low[i] = sum / stride;
  }
  const estimates = [];
  const width = frame - longest - 1;
  const difference = new Float64Array(longest + 2);
  for (let start = 0; start + frame <= low.length; start += hop) {
    let power = 0;
    for (let i = start; i < start + width; i++) power += low[i] ** 2;
    if (power < width * 0.003 ** 2) continue;
    // YIN cumulative mean normalized difference. Take the first reliable dip.
    let total = 0;
    for (let lag = 1; lag <= longest + 1; lag++) {
      let sum = 0;
      for (let i = start; i < start + width; i++) sum += (low[i] - low[i + lag]) ** 2;
      total += sum;
      difference[lag] = total > 1e-12 ? sum * lag / total : 1;
    }
    for (let lag = shortest; lag <= longest; lag++) {
      const value = difference[lag];
      const left = difference[lag - 1];
      const right = difference[lag + 1];
      if (value >= 0.14 || value > left || value >= right) continue;
      const curvature = left + right - 2 * value;
      const refined = lag + (curvature > 0 ? 0.5 * (left - right) / curvature : 0);
      estimates.push(rate / refined);
      break;
    }
  }
  low.fill(0);
  difference.fill(0);
  if (estimates.length < 4) return null;
  estimates.sort((a, b) => a - b);
  return estimates[Math.floor(estimates.length / 2)];
}
