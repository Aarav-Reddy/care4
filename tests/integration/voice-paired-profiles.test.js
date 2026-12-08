const assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const {existsSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const assets = path.resolve(__dirname, "../../.care4/voice-models");
const native = ["openvoice-v2/checkpoint.pth","reference-runtime/bin/python"]
  .every(name => existsSync(path.join(assets,name)));
const all = native && ["kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx","wav2vec2-base-960h/model_q4.onnx"]
  .every(name => existsSync(path.join(assets,name)));

function assertSameWave(actual, expected) {
  assert.equal(actual.sampleRate,expected.sampleRate);
  assert.equal(actual.samples.length,expected.samples.length);
  const digest=x=>createHash("sha256").update(x.samples).digest("hex");
  assert.equal(digest(actual),digest(expected));
}

for (const research of [false,true]) {
test((research ? "research" : "standard") + " paired playback matches both independent fits on a new sentence", {
  skip:all ? false : "Optional local speech models unavailable",timeout:360000,
}, async () => {
  const {createVoiceLabModel,ENROLLMENT_PROMPTS} = await import("../../scripts/voice_lab_model.mjs");
  const {EXTRA_ENROLLMENT_PROMPTS} = await import("../../scripts/voice_enrollment.mjs");
  const {capturePublicFixture} = await import("../../scripts/benchmark_voice_capture.mjs");
  const create = (inverseCalibration = false) => createVoiceLabModel({referenceClassifier:false,inverseCalibration});
  const takes=[], expected=[];
  const generator=await create();
  const text="Please set the blue cup on my chair.", purposes={analysis:false,synthesis:true};
  try {
    for (const [promptId,script] of Object.entries({...ENROLLMENT_PROMPTS,...EXTRA_ENROLLMENT_PROMPTS})) {
      const wave=await generator.renderPublicText(script,{mix:0.63});
      takes.push({promptId,sampleRate:16000,samples:capturePublicFixture(wave,48000)});
      wave.samples.fill(0);
    }
  } finally { await generator.close(); }
  for (const group of [takes.slice(0,2),takes]) {
    const extended = group.length > 2;
    const model=await create(research && extended);
    try {
      const {profile,enrollment}=await model.fitReadings(group,purposes);
      assert.ok(profile);
      if (research && extended) assert.equal(enrollment.inverseSelected,true);
      expected.push(await model.synthesizeText(profile,text,research && extended ? {wordRepair:true}:{}));
    } finally { await model.close(); }
  }
  const model=await create(research);
  try {
    await assert.rejects(model.fitComparison(takes.slice(0,2),purposes));
    const bad=takes.map(t=>({...t,samples:new Float32Array(t.samples.length)}));
    const failed=await model.fitComparison(bad,purposes);
    assert.equal(failed.standardProfile,null);
    assert.equal(failed.profile,null);
    const partial=await model.fitComparison([...takes.slice(0,2),...bad.slice(2)],purposes);
    assert.equal(partial.profile,null);
    assert.ok(partial.standardProfile);
    assert.deepEqual(partial.enrollment,{submitted:6,verified:2,used:0});
    assertSameWave(await model.synthesizeText(partial.standardProfile,text),expected[0]);
    model.revoke(partial.standardProfile);
    // Run the paired fit with a fresh model to match independent calibration seeds.
  } finally { await model.close(); }
  const paired=await create(research);
  try {
    const pair=await paired.fitComparison(takes,purposes);
    assert.ok(pair.standardProfile && pair.profile);
    assert.notEqual(pair.standardProfile,pair.profile);
    if (research) {
      assert.equal(pair.enrollment.inverseSelected,true);
      await assert.rejects(paired.synthesizeText(pair.standardProfile,text,{wordRepair:true}));
    }
    assertSameWave(await paired.synthesizeText(pair.standardProfile,text),expected[0]);
    assertSameWave(await paired.synthesizeText(pair.profile,text,research ? {wordRepair:true}:{}),expected[1]);
    const pending=assert.rejects(paired.synthesizeText(pair.profile,text));
    assert.equal(paired.revoke(pair.standardProfile),true);
    await pending;
    assert.equal(paired.revoke(pair.profile),false);
    await assert.rejects(paired.synthesizeText(pair.standardProfile,text));
    await assert.rejects(paired.synthesizeText(pair.profile,text));
  } finally {
    for (const take of takes) take.samples.fill(0);
    await paired.close();
  }
});
}
