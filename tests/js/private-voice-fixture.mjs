// Feed public synthetic prompts through the same microphone processor used by the Care4 page.
import assert from "node:assert/strict";
import {capturePublicFixture} from "../../scripts/benchmark_voice_capture.mjs";
import {createVoiceLabModel, ENROLLMENT_PROMPTS} from "../../scripts/voice_lab_model.mjs";

const flags = process.argv.slice(2);
assert.ok(flags.length === new Set(flags).size && flags.every(flag => ["--browser", "--extended"].includes(flag)));
const browser = flags.includes("--browser");
const prompts = flags.includes("--extended") ? {...ENROLLMENT_PROMPTS, ...(await import("../../scripts/voice_enrollment.mjs")).EXTRA_ENROLLMENT_PROMPTS} : ENROLLMENT_PROMPTS;
const browserClips = [];
const generator = await createVoiceLabModel({neuralTone: false});
try {
  const rates = [44100, 48000];
  for (const [index, text] of Object.values(prompts).entries()) {
    const audio = await generator.renderPublicText(text, {mix: 0.78});
    let peak = 0;
    for (const sample of audio.samples) peak = Math.max(peak, Math.abs(sample));
    if (browser) {
      const fixed = Int16Array.from(audio.samples, sample => Math.round(sample * 28672 / peak));
      browserClips.push({sampleRate: audio.sampleRate, data: Buffer.from(fixed.buffer).toString("base64")});
      fixed.fill(0);
      audio.samples.fill(0);
      continue;
    }
    const pcm = capturePublicFixture(audio, rates[index % rates.length], 0.9 / peak);
    try {
      const size = Buffer.alloc(4);
      size.writeUInt32BE(pcm.byteLength);
      process.stdout.write(size);
      await new Promise(resolve => process.stdout.write(Buffer.from(pcm.buffer), resolve));
    } finally {
      audio.samples.fill(0);
      pcm.fill(0);
    }
  }
  if (browser) process.stdout.write(JSON.stringify(browserClips));
} finally {
  await generator.close();
}
