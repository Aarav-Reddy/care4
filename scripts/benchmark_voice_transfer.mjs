// Independent synthesizer control. The Kitten fitting routine never sees the Kokoro weights.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {open, realpath} from "node:fs/promises";
import {fileURLToPath} from "node:url";
import {resolve} from "node:path";
import {createVoiceLabModel, loadVoiceLabRuntime} from "./voice_lab_model.mjs";
import {describe, distances, resample} from "./benchmark_voice_lab.mjs";

const fixture = new URL("../.care4/voice-models/kokoro-build/", import.meta.url);
const assets = [
  ["model_quantized.onnx", 92361116, "fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478"],
  ["bf_isabella.bin", 522240, "3754352c4aaa46d17f27654ab7518d65b62ad6163a0f55a5f4330c2da2c4e94f"],
  ["tokenizer.json", 3497, "77a02c8e164413299b4b4c403b14f8e0e1c1b727db4d46a09d6327b861060a34"],
];

async function readPublic([name, size, digest]) {
  const path = fileURLToPath(new URL(name, fixture));
  assert.equal(await realpath(path), path);
  const file = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stats = await file.stat();
    assert.ok(stats.isFile() && stats.size === size);
    const bytes = Buffer.alloc(size);
    for (let offset = 0; offset < size;) {
      const {bytesRead} = await file.read(bytes, offset, size - offset, offset);
      assert.ok(bytesRead > 0);
      offset += bytesRead;
    }
    assert.equal(createHash("sha256").update(bytes).digest("hex"), digest);
    return bytes;
  } finally {
    await file.close();
  }
}

export async function createKokoroFixture() {
  const [weights, preset, tokenizer] = await Promise.all(assets.map(readPublic));
  const vocab = JSON.parse(tokenizer).model.vocab;
  const style = new Float32Array(Uint8Array.from(preset).buffer);
  const ort = await loadVoiceLabRuntime();
  const session = await ort.InferenceSession.create(weights, {executionProviders: ["wasm"], logSeverityLevel: 4});
  async function render(phones) {
    const ids = Array.from(phones, c => {
      assert.ok(Object.hasOwn(vocab, c));
      return BigInt(vocab[c]);
    });
    const tokens = BigInt64Array.from([0n, ...ids, 0n]);
    const row = ids.length * 256;
    const input = {
      input_ids: new ort.Tensor("int64", tokens, [1, tokens.length]),
      style: new ort.Tensor("float32", style.subarray(row, row + 256), [1, 256]),
      speed: new ort.Tensor("float32", Float32Array.of(1), [1]),
    };
    let result;
    try {
      result = await session.run(input);
      const wave = result[session.outputNames[0]].data.slice();
      assert.ok(wave instanceof Float32Array && wave.length < 24000 * 10 && wave.every(Number.isFinite));
      // A floating-point synthesizer can exceed microphone full scale. Set one gain for each clip.
      const peak = wave.reduce((highest, value) => Math.max(highest, Math.abs(value)), 0);
      assert.ok(peak > 0);
      for (let i = 0; i < wave.length; i++) wave[i] *= 0.9 / peak;
      return {samples: wave, sampleRate: 24000};
    } finally {
      for (const tensor of [...Object.values(input), ...Object.values(result ?? {})]) tensor.dispose();
    }
  }
  return {render, close: () => session.release()};
}

async function main() {
  const {render, close} = await createKokoroFixture();
  const lab = await createVoiceLabModel();
  try {
    // Only these phoneme inputs define the expected labels. No demographic labels are used.
    const probes = [
      ["more", "plain", "I nˈid mˈɔɹ tˈIm."], ["more", "non_rhotic", "I nˈid mˈɔː tˈIm."],
      ["after", "plain", "plˈiz lˈʊk ˈæftɚ mˈi."], ["after", "broad_a", "plˈiz lˈʊk ˈɑːftɚ mˈi."],
    ];
    const target = describe(resample(await render("plˈiz wˈAt ə mˈOmənt.")));
    const stock = describe(resample(await lab.renderPublic("wait", {mix: 0})));
    const summary = [];
    for (const [word, intended, phones] of probes) {
      const reference = await render(phones);
      let profile;
      try {
        const fitted = await lab.fitVoice(reference, {analysis: true, synthesis: true}, word);
        profile = fitted.profile;
        const predicted = fitted.analysis.match;
        const output = profile ? describe(resample(await lab.synthesize(profile, "wait"))) : null;
        summary.push({word, intended, predicted, reason: fitted.analysis.reason,
          stockError: distances(target, stock), fittedError: output ? distances(target, output) : null});
      } finally {
        reference.samples.fill(0);
        if (profile) lab.revoke(profile);
      }
    }
    console.log(JSON.stringify({syntheticVoice: "Kokoro bf_isabella", heldOut: "wait", probes: summary}, null, 2));
  } finally {
    await close();
    await lab.close();
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main().catch(error => {
  console.error("Kokoro transfer benchmark failed.", error.message);
  process.exitCode = 1;
});
