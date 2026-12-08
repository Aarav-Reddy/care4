"use strict";

// Meta Wav2Vec2 Base 960h / Xenova ONNX. Input is a single bounded microphone turn.
// Model and runtime files are public fixed assets. Audio and text stay inside the browser.
const sampleRate = 16000;
const maxSamples = 12 * sampleRate;
const outputTokens = [
  "", "", "", "", " ", "E", "T", "A", "O", "N", "I", "H", "S", "R", "D", "L",
  "U", "M", "W", "C", "F", "G", "Y", "P", "B", "V", "K", "'", "X", "J", "Q", "Z",
];

const modelParts = [
  ["./model-1.bin", 33554432, "cbc4c9f005764c710bace0fcad0f3eb7b83fd9329e68e8375e9047d669bc07f6"],
  ["./model-2.bin", 33554432, "4f78cd1560f6705824e99de105cfa561da49ef88f26accf2edf50db290c084dd"],
  ["./model-3.bin", 22725185, "0861566aa5febebe52bc008593eb007de42afe8c7410032e745e825921ba7659"],
];
const modelDigest = "337db946188e4b3d0b4a2641dc30727a4792f70aeb1750f65a20fae471f9f217";

function normalizeSamples(message) {
  const samples = message?.samples;
  if (message?.sampleRate !== sampleRate || !(samples instanceof Float32Array) ||
      !(samples.buffer instanceof ArrayBuffer) || samples.byteLength !== samples.buffer.byteLength ||
      samples.length < sampleRate / 4 || samples.length > maxSamples ||
      Object.keys(message).length !== 2) {
    throw new Error("Invalid recording");
  }
  let sum = 0;
  for (const sample of samples) {
    if (!Number.isFinite(sample) || Math.abs(sample) > 1) throw new Error("Invalid sample");
    sum += sample;
  }
  const mean = sum / samples.length;
  let power = 0;
  for (const sample of samples) power += (sample - mean) ** 2;
  const variance = power / samples.length;
  if (variance < 1e-8) throw new Error("No usable signal");
  // The publisher uses zero mean, unit population variance, and epsilon 1e-7.
  const scale = Math.sqrt(variance + 1e-7);
  for (let index = 0; index < samples.length; index++) {
    samples[index] = (samples[index] - mean) / scale;
  }
  return samples;
}

function decodeTranscript(logits) {
  const dimensions = logits?.dims;
  const scores = logits?.data;
  if (!Array.isArray(dimensions) || dimensions.length !== 3 ||
      dimensions[0] !== 1 || dimensions[2] !== outputTokens.length ||
      !Number.isInteger(dimensions[1]) || dimensions[1] < 1 || dimensions[1] > 600 ||
      !(scores instanceof Float32Array) || scores.length !== dimensions[1] * outputTokens.length) {
    throw new Error("Unexpected recognition output");
  }
  let last = -1;
  let text = "";
  for (let frame = 0; frame < dimensions[1]; frame++) {
    const offset = frame * outputTokens.length;
    let token = 0;
    for (let id = 0; id < outputTokens.length; id++) {
      if (!Number.isFinite(scores[offset + id])) throw new Error("Invalid recognition output");
      if (scores[offset + id] > scores[offset + token]) token = id;
    }
    // CTC first collapses repeated labels, then removes the blank symbol.
    if (token !== last) text += outputTokens[token];
    last = token;
  }
  text = text.trim().replace(/ +/g, " ").toLowerCase();
  if (!/[a-z]/.test(text)) throw new Error("No recognized words");
  return text;
}

async function checksum(bytes) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return Array.from(hash, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function readPinnedAsset(path, size, digest) {
  const url = new URL(path, self.location.href);
  const response = await fetch(url, {mode: "same-origin", redirect: "error"});
  if (!response.ok || response.url !== url.href || response.headers.get("Content-Length") !== String(size)) {
    throw new Error("Recognition asset unavailable");
  }
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength !== size || await checksum(bytes) !== digest) {
    throw new Error("Invalid recognition asset");
  }
  return new Uint8Array(bytes);
}

async function loadRecognizer() {
  const ort = await import("./ort.wasm.min.mjs");
  ort.env.logLevel = "fatal";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.proxy = false;
  ort.env.wasm.wasmPaths = {mjs: new URL("./ort-wasm-simd-threaded.mjs", self.location.href).href};
  ort.env.wasm.wasmBinary = await readPinnedAsset("./ort-wasm-simd-threaded.wasm", 12361745,
    "be0e129949062ad50290ef94683fac8be5bb6156f709e030b7a5f1661a2f6c17");
  const model = new Uint8Array(89834049);
  let offset = 0;
  for (const [path, size, digest] of modelParts) {
    model.set(await readPinnedAsset(path, size, digest), offset);
    offset += size;
  }
  if (await checksum(model) !== modelDigest) throw new Error("Invalid recognition model");
  const session = await ort.InferenceSession.create(model, {
    executionProviders: ["wasm"], logSeverityLevel: 4,
  });
  return async (samples) => {
    const input = new ort.Tensor("float32", samples, [1, samples.length]);
    let outputs;
    try {
      outputs = await session.run({input_values: input});
      return decodeTranscript(outputs.logits);
    } finally {
      input.dispose();
      for (const tensor of Object.values(outputs || {})) tensor.dispose();
    }
  };
}

if (typeof WorkerGlobalScope !== "undefined" && self instanceof WorkerGlobalScope) {
  let recognizer;
  let busy = false;
  self.onmessage = async ({data}) => {
    if (busy) {
      self.postMessage({error: true});
      return;
    }
    busy = true;
    try {
      const samples = normalizeSamples(data);
      recognizer ??= loadRecognizer();
      self.postMessage({text: await (await recognizer)(samples)});
    } catch {
      self.postMessage({error: true});
    } finally {
      if (data?.samples instanceof Float32Array && data.samples.buffer instanceof ArrayBuffer &&
          data.samples.length <= maxSamples) data.samples.fill(0);
      busy = false;
    }
  };
}

if (typeof module === "object" && module.exports) {
  module.exports = {normalizeSamples, decodeTranscript};
}
