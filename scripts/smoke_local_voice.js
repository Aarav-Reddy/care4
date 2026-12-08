// Evaluate the synthetic disclosure and dialogue without saving audio.
const assert = require("node:assert/strict");
const core = require("../static/js/synthetic-speech-core.js");
const {withWorker, speechFiles} = require("./voice_smoke_worker.js");

async function main() {
  await withWorker("kitten-worker.js", speechFiles, async (send, assetsRead) => {
    assert.deepEqual(await send({text: "Unknown-name"}), {error: true});
    assert.deepEqual(assetsRead, []);
    for (const [label, text] of [
      ["disclosure", core.AUDIBLE_DISCLOSURE],
      ["dialogue", "Could you give me a moment?"],
    ]) {
      const output = await send({text});
      assert.equal(output.sampleRate, 24000);
      assert.ok(output.samples instanceof Float32Array && output.samples.length > 12000);
      let energy = 0;
      for (const value of output.samples) energy += value * value;
      const rms = Math.sqrt(energy / output.samples.length);
      assert.ok(Number.isFinite(rms) && rms > 0.002 && rms < 1);
      console.log(`PASS ${label}: ${output.samples.length} finite samples, 24000 Hz, RMS ${rms.toFixed(4)}`);
    }
  });
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
