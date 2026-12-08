// Two public Kitten voices outside the calibration pair. No personal audio enters this benchmark.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {realpath, open} from "node:fs/promises";
import {fileURLToPath, pathToFileURL} from "node:url";
import {resolve} from "node:path";
import {ACCENT_PROMPTS} from "./voice_lab_accent.mjs";
import {createVoiceLabModel, loadVoiceLabRuntime} from "./voice_lab_model.mjs";
import {seedVoiceGenerator} from "./voice_lab_pitch.mjs";
import kitten from "../static/js/kitten-worker.js";

const entries = [
  ["kitten_tts_nano_v0_8.onnx", 24369971, "f7b0afcbee92870b32b8e0276d855b954dc25470c9f051b376ac7eee537c76fc"],
  ["voices.npz", 3278902, "8aa7cee235abb0739cb51e6559685f65a4dacd95568833d05699b1633f519b3f"],
];
async function asset([name, length, hash]) {
  const path = fileURLToPath(new URL("../.care4/voice-models/kitten-nano-0.8-int8/" + name, import.meta.url));
  assert.equal(await realpath(path), path);
  const handle = await open(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size === length);
    const data = Buffer.alloc(length);
    for (let offset = 0; offset < length;) {
      const {bytesRead} = await handle.read(data, offset, length - offset, offset);
      assert.ok(bytesRead > 0);
      offset += bytesRead;
    }
    assert.equal(createHash("sha256").update(data).digest("hex"), hash);
    return data;
  } finally { await handle.close(); }
}
function preset(bank, offset, name) {
  const nameLength = bank.readUInt16LE(offset + 26);
  const npy = offset + 30 + nameLength + bank.readUInt16LE(offset + 28);
  assert.equal(bank.readUInt32LE(offset), 0x04034b50);
  assert.equal(bank.readUInt16LE(offset + 8), 0);
  assert.equal(bank.toString("ascii", offset + 30, offset + 30 + nameLength), name + ".npy");
  assert.equal(bank.toString("ascii", npy + 1, npy + 6), "NUMPY");
  const start = npy + 10 + bank.readUInt16LE(npy + 8);
  return new Float32Array(Uint8Array.from(bank.subarray(start, start + 409600)).buffer);
}
export async function createHeldOutKittenFixture(name = "expr-voice-3-m") {
  const offsets = {"expr-voice-2-m":0, "expr-voice-2-f":409796, "expr-voice-3-m":819592, "expr-voice-3-f":1229388, "expr-voice-4-m":1639184, "expr-voice-4-f":2048980,
    "expr-voice-5-m":2458776, "expr-voice-5-f":2868572};
  assert.ok(Object.hasOwn(offsets,name));
  const [weights, bank] = await Promise.all(entries.map(asset));
  const runtime = await loadVoiceLabRuntime();
  return kitten.createSynthesizer(runtime, seedVoiceGenerator(weights, "challenge"),
    preset(bank, offsets[name], name));
}
// Handwritten challenge transcriptions keep ground truth independent of the application's pronunciation edits.
const words = {the: "ðə", last: "lˈæst", task: "tˈæsk", needs: "nˈidz", more: "mˈɔɹ", care: "kˈɛɹ",
  please: "plˈiz", ask: "ˈæsk", for: "fɔɹ", time: "tˈaɪm", after: "ˈæftɚ", class: "klˈæs"};
function challengePhones(word, rhoticity, bath) {
  const alternates = {more: "mˈɔː", care: "kˈɛə", for: "fɔː"};
  const broad = {last: "lˈɑːst", task: "tˈɑːsk", ask: "ˈɑːsk", class: "klˈɑːs"};
  if (word === "after") return (bath === "broad_a" ? "ˈɑːft" : "ˈæft") + (rhoticity === "r_absent" ? "ə" : "ɚ");
  if (rhoticity === "r_absent" && Object.hasOwn(alternates, word)) return alternates[word];
  if (bath === "broad_a" && Object.hasOwn(broad, word)) return broad[word];
  assert.ok(Object.hasOwn(words, word));
  return words[word];
}
async function main() {
  assert.ok(process.argv.length === 2 || (process.argv.length === 3 && process.argv[2] === "--development"));
  const development = process.argv[2] === "--development";
  const [weights, bank] = await Promise.all(entries.map(asset));
  const runtime = await loadVoiceLabRuntime();
  const lab = await createVoiceLabModel({neuralTone: false, referenceClassifier: false});
  const cases = [
    {voice: development ? "expr-voice-3-m" : "expr-voice-5-m", offset: development ? 819592 : 2458776,
      combinations: [["r_present", "short_a"], ["r_absent", "broad_a"]]},
    {voice: development ? "expr-voice-4-f" : "expr-voice-5-f", offset: development ? 2048980 : 2868572,
      combinations: [["r_absent", "short_a"], ["r_present", "broad_a"]]},
  ];
  const rows = [];
  try {
    for (const {voice, offset, combinations} of cases) {
      const generate = await kitten.createSynthesizer(runtime, seedVoiceGenerator(weights, "challenge"), preset(bank, offset, voice));
      try {
        for (const [rhoticity, bath] of combinations) {
          const readings = [];
          try {
            for (const [promptId, text] of Object.entries(ACCENT_PROMPTS)) {
              const output = await generate(text, "PLAIN.STANDARD.CLEAR", null, 0.8, word => challengePhones(word, rhoticity, bath));
              const peak = output.samples.reduce((a, b) => Math.max(a, Math.abs(b)), 0);
              for (let i = 0; i < output.samples.length; i++) output.samples[i] *= 0.9 / peak;
              readings.push({promptId, ...output});
            }
            const {analysis} = await lab.fitReadings(readings, {analysis: true, synthesis: false});
            rows.push({voice, expected: {rhoticity, bath}, returned: analysis?.settings ?? {},
              evidence: analysis?.features ?? [], reason: analysis?.reason});
            process.stderr.write("Completed pronunciation condition " + rows.length + "/4.\n");
          } finally { for (const audio of readings) audio.samples.fill(0); }
        }
      } finally { await generate.close(); }
    }
  } finally { await lab.close(); }
  const counts = {correct: 0, wrong: 0, abstained: 0};
  for (const row of rows) {
    for (const feature of ["rhoticity", "bath"]) {
      const predicted = row.returned[feature];
      counts[predicted === undefined ? "abstained" : predicted === row.expected[feature] ? "correct" : "wrong"]++;
    }
  }
  console.log(JSON.stringify({split: development ? "development" : "held_out", conditions: rows.length,
    featureDecisions: rows.length * 2, counts, rows}, null, 2));
}
if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  main().catch(error => { console.error("Pronunciation benchmark failed.", error.message); process.exitCode = 1; });
}
