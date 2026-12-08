const assert = require("node:assert/strict");
const {existsSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const smoke = require("../../scripts/voice_smoke_worker.js");
const installed = ["openvoice-v2/checkpoint.pth","reference-runtime/bin/python",
  "kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx","wav2vec2-base-960h/model_q4.onnx"]
  .every(name => existsSync(path.join(smoke.assets,name)));

test("the trained converter speaks two new sentences, including an unfamiliar spelling", {
  skip:installed?false:"Optional local speech models unavailable",timeout:180000,
},async () => {
  const {createVoiceLabModel,ENROLLMENT_PROMPTS} = await import("../../scripts/voice_lab_model.mjs");
  const {resample,wordErrors} = await import("../../scripts/benchmark_voice_lab.mjs");
  const model = await createVoiceLabModel();
  const reads=[], clips=[];
  try {
    for (const [promptId,text] of Object.entries(ENROLLMENT_PROMPTS)) {
      reads.push({promptId,...await model.renderPublicText(text,{mix:0.63})});
    }
    const fitted=await model.fitReadings(reads,{analysis:false,synthesis:true});
    assert.ok(fitted.profile);
    await assert.rejects(model.synthesizeText(fitted.profile, "Keep the door open.", {wordRepair:true}),
      /Invalid practice synthesis request/);
    for (const text of ["Please leave my window open.","The moonbeam lights the chair."]) {
      for (const neuralTone of [false,true]) {
        const wave=await model.synthesizeText(fitted.profile,text,{neuralTone});
        assert.equal(wave.sampleRate,24000);
        clips.push({text,samples:resample(wave),neuralTone});
      }
    }
    model.revoke(fitted.profile);
    await assert.rejects(model.synthesizeText(fitted.profile,"Please leave my window open."));
  } finally { for (const r of reads) r.samples.fill(0); await model.close(); }

  const parts=["model-1.bin","model-2.bin","model-3.bin"].map(name =>
    [name,path.join(smoke.assets,"wav2vec2-base-960h","q4-"+name)]);
  try {
    await smoke.withWorker("asr-worker.js",parts,async send => {
      for (const {text,samples,neuralTone} of clips) {
        const decoded=await send({samples,sampleRate:16000});
        assert.deepEqual(wordErrors(text,decoded.text??""),{errors:0,words:5}, "Conversion enabled: "+neuralTone);
      }
    });
  } finally { for (const clip of clips) clip.samples.fill(0); }
});
