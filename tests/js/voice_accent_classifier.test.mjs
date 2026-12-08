import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {existsSync} from "node:fs";
import {fileURLToPath} from "node:url";
import test from "node:test";
import {classifyAccentReferences, compareReferenceWinners} from "../../scripts/voice_accent_classifier.mjs";

test("only two valid agreeing indices give a group from the trained reference set", () => {
  const matches = Array.from({length:16}, (_, i) => compareReferenceWinners(i, i));
  assert.equal(new Set(matches.map(r => r.label)).size, 16);
  assert.ok(matches.every(r => r.status === "match" && r.label && r.readings === 2));
  assert.equal(compareReferenceWinners(0, 1).status, "uncertain");
  assert.equal(compareReferenceWinners(255, 1).status, "uncertain");
  assert.equal(compareReferenceWinners(1, 255).status, "uncertain");
  assert.equal(compareReferenceWinners(16, 16).status, "unavailable");
});

test("empty, short and malformed input cannot produce a reference classification", async () => {
  const one = {samples:new Float32Array(4096), sampleRate:16000};
  for (const clips of [[], [one], [one, one]]) {
    const result = await classifyAccentReferences(clips);
    assert.equal(result.status, "uncertain");
    assert.equal(result.readings, clips.length);
    assert.equal(result.label, undefined);
  }
  await assert.rejects(classifyAccentReferences([one, one, one]));
  await assert.rejects(classifyAccentReferences([{samples:new Float32Array(16000).fill(NaN),sampleRate:16000}]));
});

const model = new URL("../../.care4/voice-models/commonaccent/embedding_model.ckpt", import.meta.url);
const kitten = new URL("../../.care4/voice-models/kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx", import.meta.url);
const kokoro = new URL("../../.care4/voice-models/kokoro-build/model_quantized.onnx", import.meta.url);
const runtime = new URL("../../.care4/voice-models/reference-runtime/bin/python", import.meta.url);
test("closing the owner pipe ends the classifier subprocess before it can return a result", {
  skip: !existsSync(runtime), timeout:10000,
}, async () => {
  const worker = fileURLToPath(new URL("../../scripts/voice_accent_classifier.py", import.meta.url));
  const child = spawn(fileURLToPath(runtime), ["-I", "-B", worker, String(process.pid)],
    {env:{HF_HUB_OFFLINE:"1"}, stdio:["pipe","pipe","ignore"]});
  let output = 0;
  child.stdout.on("data", bytes => { output += bytes.length; });
  child.stdin.on("error", () => {});
  try {
    const ended = new Promise((resolve, reject) => { child.once("error", reject); child.once("close", resolve); });
    // Complete the two frames, then close the descriptor to mimic a withdrawn session.
    const frame = Buffer.alloc(8 + 4 * 8000);
    frame.writeUInt32LE(16000);
    frame.writeUInt32LE(8000, 4);
    child.stdin.end(Buffer.concat([frame, frame]));
    assert.equal(await ended, 1);
    assert.equal(output, 0);
  } finally { child.kill("SIGKILL"); }
});

test("trained CommonAccent separates two public synthetic voices and rejects their mixed pair", {
  skip: [model, kitten, kokoro, runtime].some(p => !existsSync(p)), timeout:180000,
}, async () => {
  const {compareSyntheticReferenceGroups} = await import("../../scripts/benchmark_accent_classifier.mjs");
  const {results} = await compareSyntheticReferenceGroups();
  assert.equal(results.kittenStock.label, "United States");
  assert.equal(results.kittenStock.readings, 2);
  assert.equal(results.kokoroIsabella.label, "England");
  for (const row of [results.kokoroThenKitten, results.kittenThenKokoro]) {
    assert.equal(row.status, "uncertain");
    assert.match(row.reason, /different reference groups/);
  }
  assert.equal(results.silenceThenKitten.status, "uncertain");
});
