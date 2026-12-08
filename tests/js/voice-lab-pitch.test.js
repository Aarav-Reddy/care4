const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {createHash} = require("node:crypto");

test("pitch estimation follows periodic signals across input rates", async () => {
  const {estimatePitchHz} = await import("../../scripts/voice_lab_pitch.mjs");
  for (const [rate, hz] of [[16000, 95], [24000, 188], [44100, 282]]) {
    const wave = Float32Array.from({length: rate / 2}, (_, i) =>
      0.1 * Math.sin(2 * Math.PI * i * hz / rate) + 0.08 * Math.sin(4 * Math.PI * i * hz / rate));
    assert.ok(Math.abs(estimatePitchHz(wave, rate) - hz) < 2);
  }
});

test("pitch estimator abstains on silence, DC, noise, and invalid recordings", async () => {
  const {estimatePitchHz, steerPitchHead} = await import("../../scripts/voice_lab_pitch.mjs");
  const wave = new Float32Array(4000);
  assert.equal(estimatePitchHz(wave, 16000), null);
  assert.equal(estimatePitchHz(wave.fill(0.8), 16000), null);
  assert.equal(estimatePitchHz(wave.fill(NaN), 16000), null);
  let seed = 17;
  for (let i = 0; i < wave.length; i++) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    wave[i] = seed / 2 ** 32 - 0.5;
  }
  assert.equal(estimatePitchHz(wave, 16000), null);
  assert.throws(() => steerPitchHead(new Uint8Array(256), 3));
});

const checkpoint = path.resolve(__dirname, "../../.care4/voice-models/kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx");
function readPublic(pathname, size) {
  assert.equal(fs.realpathSync(pathname), pathname);
  const file = fs.openSync(pathname, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
  try {
    const info = fs.fstatSync(file);
    assert.ok(info.isFile() && info.size === size);
    const bytes = Buffer.alloc(size);
    for (let offset = 0; offset < bytes.length;) {
      const read = fs.readSync(file, bytes, offset, bytes.length - offset, offset);
      assert.ok(read > 0);
      offset += read;
    }
    return bytes;
  } finally { fs.closeSync(file); }
}

test("each derived checkpoint has the expected weights and preserves the publisher file", {
  skip: fs.existsSync(checkpoint) ? false : "Optional KittenTTS checkpoint is unavailable",
}, async () => {
  const {steerPitchHead} = await import("../../scripts/voice_lab_pitch.mjs");
  const stock = readPublic(checkpoint, 24369971);
  const digest = data => createHash("sha256").update(data).digest("hex");
  const initial = digest(stock);
  for (const semitones of [-3, 3]) {
    const revised = Buffer.from(steerPitchHead(stock, semitones));
    assert.deepEqual(revised.subarray(0, 1684205), stock.subarray(0, 1684205));
    assert.deepEqual(revised.subarray(1684461, 1684500), stock.subarray(1684461, 1684500));
    assert.deepEqual(revised.subarray(1684504), stock.subarray(1684504));
    for (const [start, count] of [[1684205, 64], [1684500, 1]]) {
      for (let i = start; i < start + count * 4; i += 4) {
        assert.equal(revised.readFloatLE(i), Math.fround(stock.readFloatLE(i) * 2 ** (semitones / 12)));
      }
    }
  }
  assert.equal(digest(stock), initial);
  assert.throws(() => steerPitchHead(stock, 12));
});

test("fresh sessions reproduce each seeded fixture and keep the reference waveform distinct", {
  skip: fs.existsSync(checkpoint) ? false : "Optional KittenTTS checkpoint is unavailable",
  timeout: 60000,
}, async () => {
  const {seedVoiceGenerator} = await import("../../scripts/voice_lab_pitch.mjs");
  const {loadVoiceLabRuntime} = await import("../../scripts/voice_lab_model.mjs");
  const {createSynthesizer} = require("../../static/js/kitten-worker.js");
  const stock = readPublic(checkpoint, 24369971);
  const bytes = readPublic(path.join(path.dirname(checkpoint), "preset.f32"), 409600);
  assert.equal(createHash("sha256").update(bytes).digest("hex"), "5e0b649453ac74ca91dfc6730fb318567fc34a24bca9e910cdb39f07e611a83f");
  const preset = new Float32Array(Uint8Array.from(bytes).buffer);
  const ort = await loadVoiceLabRuntime();
  const hashes = [];
  for (const role of ["reference", "reference", "challenge", "challenge"]) {
    const render = await createSynthesizer(ort, seedVoiceGenerator(stock, role), preset);
    try {
      const audio = await render("I need more time.");
      hashes.push(createHash("sha256").update(Buffer.from(audio.samples.buffer)).digest("hex"));
      audio.samples.fill(0);
    } finally { await render.close(); }
  }
  assert.equal(hashes[0], hashes[1]);
  assert.equal(hashes[2], hashes[3]);
  assert.notEqual(hashes[0], hashes[2]);
});

test("speaker pitch changes only the seeded projection for a fractional semitone request", {
  skip: fs.existsSync(checkpoint) ? false : "Optional KittenTTS checkpoint is unavailable",
}, async () => {
  const {seedVoiceGenerator,fitPitchProjection} = await import("../../scripts/voice_lab_pitch.mjs");
  const stock = readPublic(checkpoint,24369971);
  const semitones = 1.75;
  const expected = Buffer.from(seedVoiceGenerator(stock,"reference"));
  for (const [start,count] of [[1684237,64],[1684532,1]]) {
    for (let i=start; i<start+4*count; i+=4) expected.writeFloatLE(expected.readFloatLE(i)*2**(semitones/12),i);
  }
  assert.deepEqual(Buffer.from(fitPitchProjection(stock,semitones,"reference")),expected);
  for (const value of [Infinity,NaN,-7.01,7.01]) assert.throws(() => fitPitchProjection(stock,value,"reference"));
});
