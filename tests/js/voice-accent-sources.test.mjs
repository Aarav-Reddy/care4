import assert from "node:assert/strict";
import test from "node:test";
import { sourceWave, validateSourceProtocol } from "../../scripts/benchmark_voice_accent_sources.mjs";

const control = { id: "control", label: "Synthetic control", description: "Stock source.", words: {} };
const example = { id: "indian", label: "Synthetic example", description: "A specific phone override.", words: { door: "ɖˈoːɹ" } };
const protocol = {
  version: 1,
  sourcePreset: "Kitten expr-voice-4-f",
  sourceSeedRole: "challenge",
  sourceSpeed: 0.8,
  referenceTexts: ["Do not open that blue door.", "Please bring the warm water."],
  profiles: [control],
};

test("a later profile can extend the fixed stock source protocol", () => {
  assert.deepEqual(validateSourceProtocol(protocol), [control]);
  assert.deepEqual(validateSourceProtocol({ ...protocol, profiles: [control, example] }), [control, example]);
  assert.throws(() => validateSourceProtocol({ ...protocol, sourceSpeed: 1 }));
  assert.throws(() => validateSourceProtocol({ ...protocol, sourceSeedRole: "reference" }));
  assert.throws(() => validateSourceProtocol({ ...protocol, referenceTexts: [...protocol.referenceTexts].reverse() }));
  assert.throws(() => validateSourceProtocol({ ...protocol, profiles: [control, example, example] }), /duplicated/u);
});

test("a profile rejects unregistered words and invalid or unchanged phones", () => {
  for (const [words, error] of [
    [{ enough: "ɪnˈʌf" }, /outside the fixed study/u],
    [{ door: "dˈɔɹ" }, /change the stock/u],
    [{ door: "d ˈɔɹ" }, /Invalid pronunciation symbols/u],
    [{ door: "d̪ˈɔɹ" }, /Unknown phoneme/u],
  ]) {
    assert.throws(() => validateSourceProtocol({ ...protocol, profiles: [control, { ...example, words }] }), error);
  }
});

test("source WAV retains the entire clip as bounded little-endian PCM16", () => {
  const sampleRate = 24000;
  const samples = new Float32Array(sampleRate);
  samples[0] = -0.5;
  samples[samples.length - 1] = 0.25;
  const bytes = sourceWave({ samples, sampleRate });
  assert.equal(bytes.toString("ascii", 0, 4), "RIFF");
  assert.equal(bytes.toString("ascii", 8, 16), "WAVEfmt ");
  assert.equal(bytes.readUInt16LE(20), 1);
  assert.equal(bytes.readUInt16LE(22), 1);
  assert.equal(bytes.readUInt32LE(24), 24000);
  assert.equal(bytes.readUInt16LE(34), 16);
  assert.equal(bytes.toString("ascii", 36, 40), "data");
  assert.equal(bytes.readUInt32LE(40), 48000);
  assert.equal(bytes.readInt16LE(44), -29490);
  assert.equal(bytes.readInt16LE(bytes.length - 2), 14745);
  assert.equal(samples[0], -0.5);
  assert.throws(() => sourceWave({ samples: new Float32Array(sampleRate * 7), sampleRate }), /duration/u);
  assert.throws(() => sourceWave({ samples: new Float32Array(sampleRate), sampleRate }), /audible/u);
  samples[3] = NaN;
  assert.throws(() => sourceWave({ samples, sampleRate }), /Invalid source samples/u);
});
