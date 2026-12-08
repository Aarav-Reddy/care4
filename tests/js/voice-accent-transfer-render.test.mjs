import assert from "node:assert/strict";
import test from "node:test";
import {enrollment} from "../../scripts/benchmark_voice_browser_fixtures.mjs";
import {decodeTrialWave, encodeTrialWave, selectSyntheticSource} from "../../scripts/render_voice_accent_transfer.mjs";

const sentences = ["Do not open that blue door.", "Please bring the warm water."];

function manifest() {
  const id = "nigerian";
  const clips = (kind, texts) => texts.map((text, index) =>
    ({file:`${id}-${kind}-${index}.wav`, text, sha256:"a".repeat(64)}));
  return {version:1, syntheticOnly:true, sources:[{id, label:"Synthetic pronunciation probe",
    enrollment:clips("enroll", Object.values(enrollment)), reference:clips("reference", sentences)}]};
}

test("the renderer requires fixed synthetic scripts, exact local names, and hashes", () => {
  const good = manifest();
  assert.deepEqual(selectSyntheticSource(good, "nigerian"), good.sources[0]);
  const wrongCases = [
    value => { value.version = 2; },
    value => { value.syntheticOnly = false; },
    value => { value.sources.push(value.sources[0]); },
    value => { value.sources[0].enrollment.pop(); },
    value => { value.sources[0].enrollment.reverse(); },
    value => { value.sources[0].reference[0].file = "../nigerian-reference-0.wav"; },
    value => { value.sources[0].reference[0].sha256 = "a".repeat(63); },
    value => { value.sources[0].reference[1].text = "Other words."; },
  ];
  for (const edit of wrongCases) {
    const value = manifest();
    edit(value);
    assert.throws(() => selectSyntheticSource(value, "nigerian"));
  }
  assert.throws(() => selectSyntheticSource(good, "../../input"));
});

test("PCM encoding keeps every frame and the audible sample values", () => {
  const audio = {sampleRate:24000, samples:new Float32Array(6001)};
  audio.samples[0] = -1;
  audio.samples[2951] = 0.375;
  audio.samples[6000] = 32767 / 32768;
  const bytes = encodeTrialWave(audio);
  assert.deepEqual(decodeTrialWave(bytes, 1), audio);
  assert.throws(() => decodeTrialWave(bytes.subarray(0, -1), 1));
  assert.throws(() => decodeTrialWave(bytes, 0.25));
  bytes.writeUInt16LE(2, 22);
  assert.throws(() => decodeTrialWave(bytes, 1));
  audio.samples[8] = NaN;
  assert.throws(() => encodeTrialWave(audio));
});
