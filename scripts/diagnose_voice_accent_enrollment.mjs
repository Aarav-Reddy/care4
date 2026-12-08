// Replay ordinary enrollment recognition on fixed, hash-checked synthetic inputs.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { constants } from "node:fs";
import { open, realpath } from "node:fs/promises";
import path from "node:path";
import speech from "../static/js/asr-worker.js";
import { checkedDir, enrollment, readJson, root } from "./benchmark_voice_browser_fixtures.mjs";
import { capturePublicFixture } from "./benchmark_voice_capture.mjs";
import { readWave, selectSyntheticSource } from "./render_voice_accent_transfer.mjs";
import { ACCENT_PROMPTS, alignAccentWords } from "./voice_lab_accent.mjs";
import { loadVoiceLabRuntime } from "./voice_lab_model.mjs";

const modelSha256 = "337db946188e4b3d0b4a2641dc30727a4792f70aeb1750f65a20fae471f9f217";
const sampleRate = 16000;
const digest = bytes => createHash("sha256").update(bytes).digest("hex");

async function pinnedRecognizer() {
  const file = path.join(root, ".care4/voice-models/wav2vec2-base-960h/model_q4.onnx");
  assert.equal(await realpath(file), file);
  const handle = await open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size === 89834049);
    const weights = await handle.readFile();
    assert.equal(digest(weights), modelSha256);
    return weights;
  } finally { await handle.close(); }
}

async function diagnosePrompt(ort, session, dir, record, id) {
  assert.equal(record.text, enrollment[id]);
  const audio = await readWave(dir, record, 6);
  let samples, normalized, input, outputs;
  try {
    samples = capturePublicFixture(audio, 48000);
    const peak = samples.reduce((max, value) => Math.max(max, Math.abs(value)), 0);
    const clipped = samples.reduce((count, value) => count + Number(Math.abs(value) >= 0.995), 0);
    assert.ok(samples.length >= sampleRate * 0.12 && samples.length <= sampleRate * 6 && peak >= 0.012 && peak <= 1 &&
      clipped / samples.length < 0.012 && samples.every(Number.isFinite));
    normalized = speech.normalizeSamples({ samples: samples.slice(), sampleRate });
    input = new ort.Tensor("float32", normalized, [1, normalized.length]);
    outputs = await session.run({ input_values: input });
    const observed = speech.decodeTranscript(outputs.logits);
    const expected = record.text.toLowerCase().replace(/[.!?]$/u, "");
    const core = Object.hasOwn(ACCENT_PROMPTS, id);
    const segments = core ? alignAccentWords({ samples, sampleRate }, outputs.logits, id) : null;
    return {
      id,
      file: record.file,
      sha256: record.sha256,
      expected,
      observed,
      seconds: samples.length / sampleRate,
      peak,
      recordingCheck: "passed",
      gate: core ? "word-alignment" : "exact-transcript",
      passed: core ? segments !== null : observed === expected,
      ...(segments && { alignedWords: segments.map(({ word, alignment }) => ({ word, alignment })) }),
    };
  } finally {
    audio.samples.fill(0);
    samples?.fill(0);
    normalized?.fill(0);
    input?.dispose();
    for (const tensor of Object.values(outputs ?? {})) {
      tensor.data.fill(0);
      tensor.dispose();
    }
  }
}

async function main() {
  assert.equal(process.argv.length, 2, "Expected no arguments");
  const dir = await checkedDir(path.join(root, ".care4/voice-evaluation/accent-transfer"));
  const manifest = await readJson(dir, "source-manifest.json");
  const [ort, weights] = await Promise.all([loadVoiceLabRuntime(), pinnedRecognizer()]);
  const session = await ort.InferenceSession.create(weights, { executionProviders: ["wasm"], logSeverityLevel: 4 });
  const report = {
    version: 1,
    syntheticOnly: true,
    model: "Xenova Wav2Vec2 Base 960h Q4",
    modelSha256,
    capture: "Original trial WAV reader and production microphone worklet fixture at 48 kHz, returning 16 kHz PCM.",
    method: "Replay the pinned recognizer, the original greedy decoder, and the core word aligner with its default reference setting. For extra prompts, compare the greedy transcript to the original exact text rule. Cross-check against the saved ordinary fit results.",
    scope: "The replay measures the recognition gate. The saved six-reading fit verifies the total number that also passed acoustic description.",
    sources: [],
  };
  try {
    for (const id of ["control", "indian", "nigerian", "hong-kong"]) {
      const source = selectSyntheticSource(manifest, id);
      const sourceSha256 = digest(JSON.stringify(source));
      const fit = {};
      for (const arm of ["two", "six"]) {
        const result = await readJson(dir, `${id}-openvoice-${arm}.json`);
        assert.equal(result.sourceSha256, sourceSha256);
        fit[arm] = { status: result.status, verified: result.enrollment.verified, used: result.enrollment.used };
      }
      const prompts = [];
      for (const [i, record] of source.enrollment.entries()) {
        prompts.push(await diagnosePrompt(ort, session, dir, record, Object.keys(enrollment)[i]));
      }
      const bothCore = prompts.slice(0, 2).every(prompt => prompt.passed);
      const eligibleSix = bothCore && prompts.slice(2).some(prompt => prompt.passed);
      assert.equal(prompts.filter(prompt => prompt.passed).length, fit.six.verified);
      assert.equal(bothCore, fit.two.status === "rendered");
      assert.equal(eligibleSix, fit.six.status === "rendered");
      report.sources.push({ id, sourceSha256, fit, bothCore, eligibleSix, prompts });
    }
  } finally { await session.release(); }
  report.decidingCheck = "Normal synthesis requires both core readings to pass word alignment and acoustic description. Six-reading synthesis also requires at least one verified extra reading.";
  if (report.sources.filter(source => source.id !== "control").every(source =>
    source.prompts.slice(0, 2).every(prompt => !prompt.passed))) {
    report.decidingCheck += " Every experimental source failed both core alignments.";
  }
  report.caveat = "These transcripts measure recognition of hand-edited synthetic pronunciations. They cannot establish how the guard treats real speakers or regional speech.";
  const prompts = report.sources.flatMap(source => source.prompts);
  report.summary = {
    recordingsPassingAudioCheck: prompts.filter(prompt => prompt.recordingCheck === "passed").length,
    coreReadingsPassingAlignment: prompts.filter(prompt => prompt.gate === "word-alignment" && prompt.passed).length,
    extraReadingsPassingExactTranscript: prompts.filter(prompt => prompt.gate === "exact-transcript" && prompt.passed).length,
  };
  console.log(JSON.stringify(report, null, 2));
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
