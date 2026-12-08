const assert = require("node:assert/strict");
const {existsSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const modelRoot = path.resolve(__dirname,"../../.care4/voice-models");
const installed = ["openvoice-v2/checkpoint.pth","reference-runtime/bin/python",
  "kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx","wav2vec2-base-960h/model_q4.onnx"]
  .every(name => existsSync(path.join(modelRoot,name)));

test("extended enrollment excludes wrong and silent readings and requires separate synthesis permission", {
  skip:installed ? false : "Optional local voice models unavailable", timeout:240000,
}, async () => {
  const {createVoiceLabModel,ENROLLMENT_PROMPTS} = await import("../../scripts/voice_lab_model.mjs");
  const {EXTRA_ENROLLMENT_PROMPTS} = await import("../../scripts/voice_enrollment.mjs");
  const model = await createVoiceLabModel();
  const takes = [];
  try {
    for (const [promptId,text] of Object.entries({...ENROLLMENT_PROMPTS,...EXTRA_ENROLLMENT_PROMPTS})) {
      takes.push({promptId,...await model.renderPublicText(text,{mix:0.63})});
    }
    const choices={analysis:false,synthesis:true};
    await assert.rejects(model.fitReadings(takes,{analysis:true,synthesis:false}));
    await assert.rejects(model.fitReadings(takes.slice(0,4),choices));
    await assert.rejects(model.fitReadings([...takes.slice(0,5),takes[4]],choices));
    const silence = new Float32Array(16000);
    const unconfirmed=takes.map((take,i)=>i<2 ? take : {...take,samples:silence,sampleRate:16000});
    const refused=await model.fitReadings(unconfirmed,choices);
    assert.equal(refused.profile,null);
    assert.deepEqual(refused.enrollment,{submitted:6,verified:2,used:0});
    const partial = takes.map((take,i)=>i===4 ? {...take,samples:silence,sampleRate:16000} :
      i===5 ? {...takes[0],promptId:take.promptId} : take);
    const result=await model.fitReadings(partial,choices);
    assert.ok(result.profile);
    assert.deepEqual(result.enrollment,{submitted:6,verified:4,used:4});
    assert.equal(result.analysis,null);
    const audio=await model.synthesizeText(result.profile,"Please open the blue door.");
    assert.ok(audio.samples.every(x=>Number.isFinite(x) && Math.abs(x)<=1));
    audio.samples.fill(0);
    model.revoke(result.profile);
    await assert.rejects(model.synthesizeText(result.profile,"Please open the blue door."));
  } finally {
    for (const take of takes) take.samples.fill(0);
    await model.close();
  }
});
