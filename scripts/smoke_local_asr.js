// Both models run locally. The fixture is generated in memory and contains no human recording.
const assert = require("node:assert/strict");
const path = require("node:path");
const {withWorker, assets, speechFiles} = require("./voice_smoke_worker.js");

function resampleFixture(audio) {
  assert.equal(audio.sampleRate, 24000);
  // Low-pass and resample the synthetic fixture from 24 kHz to mono 16 kHz.
  const samples = new Float32Array(Math.floor(audio.samples.length * 2 / 3));
  for (let i = 0; i < samples.length; i++) {
    const position = i * 1.5;
    const center = Math.floor(position);
    let value = 0;
    let weight = 0;
    for (let j = Math.max(0, center - 12); j <= Math.min(audio.samples.length - 1, center + 12); j++) {
      const distance = position - j;
      const angle = distance * Math.PI * 2 / 3;
      const sinc = angle === 0 ? 1 : Math.sin(angle) / angle;
      const window = 0.5 + 0.5 * Math.cos(Math.PI * distance / 13);
      value += sinc * window * audio.samples[j];
      weight += sinc * window;
    }
    samples[i] = Math.max(-1, Math.min(1, value / weight));
  }
  audio.samples.fill(0);
  return samples;
}

async function main() {
  const phrases = ["Could you give me a moment?", "I do not want to finish the familiar activity."];
  const recordings = await withWorker("kitten-worker.js", speechFiles, async (send) => {
    const generated = [];
    for (const text of phrases) generated.push(resampleFixture(await send({text})));
    return generated;
  });
  const pieces = ["model-1.bin", "model-2.bin", "model-3.bin"].map((name) =>
    [name, path.join(assets, "wav2vec2-base-960h", `q4-${name}`)]);
  await withWorker("asr-worker.js", pieces, async (send, assetsRead) => {
    assert.deepEqual(await send({samples: new Float32Array(16000), sampleRate: 16000}), {error: true});
    assert.deepEqual(assetsRead, []);
    for (const [index, clip] of recordings.entries()) {
      // One turn starts and ends with normal push-to-talk silence.
      const margin = index === 0 ? 0 : 4000;
      const samples = new Float32Array(clip.length + 2 * margin);
      samples.set(clip, margin);
      clip.fill(0);
      const result = await send({samples, sampleRate: 16000});
      assert.equal(result?.text, phrases[index].toLowerCase().slice(0, -1));
      assert.ok(samples.every((sample) => sample === 0));
    }
    console.log("PASS local English ASR: synthetic speech recognized, silence rejected, input samples cleared");
  });
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
