const assert = require("node:assert/strict");
const {existsSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");

test("private text accepts new sentences and bounded English spelling without changing the care script tokenizer", async () => {
  const {basePracticePhones,validatePracticeText} = await import("../../scripts/voice_lab_text.mjs");
  const kitten = require("../../static/js/kitten-worker.js");
  const text = "Will you bring my blue blanket to the kitchen?";
  assert.equal(validatePracticeText(" " + text), text);
  assert.equal(validatePracticeText("A moonbeam lights the veranda."), "A moonbeam lights the veranda.");
  assert.notDeepEqual(kitten.prepareText("Moonbeam.", undefined, basePracticePhones),
    kitten.prepareText("Moonlight.", undefined, basePracticePhones));
  assert.throws(() => kitten.prepareText("Moonbeam."));
  for (const invalid of [null, {}, "", "'room", "🚪", "ok\nroom", "Go 4.", "let''s go", "x".repeat(25), "go ".repeat(21), "a ".repeat(61)]) {
    assert.throws(() => validatePracticeText(invalid));
  }
});

test("the recording-derived filter follows a known change in spectrum on a new signal", async () => {
  const {measureResponse,fitResponse,applyResponse,clearResponse} = await import("../../scripts/voice_lab_response.mjs");
  const {describe,distances,resample} = await import("../../scripts/benchmark_voice_lab.mjs");
  const rate = 24000;
  function vowel(frequency, colored) {
    let smooth = 0;
    const samples = Float32Array.from({length:rate}, (_,i) => {
      let v=0;
      for (let k=1; k<=28; k++) v += Math.sin(i*2*Math.PI*frequency*k/rate)/(k**0.7);
      v *= 0.20*(0.5-0.5*Math.cos(2*Math.PI*i/rate));
      smooth += 0.13*(v-smooth);
      return colored ? smooth : v;
    });
    return {samples,sampleRate:rate};
  }
  const curve = fitResponse([125,177].map(hz => [measureResponse(vowel(hz,true)),measureResponse(vowel(hz,false))]));
  const conflicting = fitResponse([
    [measureResponse(vowel(125,true)),measureResponse(vowel(125,false))],
    [measureResponse(vowel(177,false)),measureResponse(vowel(177,true))],
  ]);
  const unchanged = vowel(152,false);
  const waveform = unchanged.samples.slice();
  const held = applyResponse(unchanged,conflicting);
  assert.ok(held.samples.every((v,i) => Math.abs(v-waveform[i]) < 1e-6));
  clearResponse(conflicting);
  held.samples.fill(0);
  waveform.fill(0);
  const target = describe(resample(vowel(152,true)));
  const stock = describe(resample(vowel(152,false)));
  const sample = vowel(152,false);
  const adapted = applyResponse(sample,curve);
  assert.ok(sample.samples.every(n => n===0));
  const fitted = describe(resample(adapted));
  assert.ok(distances(target,fitted).envelopeDb < distances(target,stock).envelopeDb * 0.9);
  clearResponse(curve);
  assert.ok(curve.voiced.every(v=>v===0) && curve.friction.every(v=>v===0));
});

const weights = path.resolve(__dirname,"../../.care4/voice-models");
const hasModels = existsSync(path.join(weights,"kitten-nano-0.8-int8/kitten_tts_nano_v0_8.onnx")) &&
  existsSync(path.join(weights,"wav2vec2-base-960h/model_q4.onnx"));
test("two recorded prompts condition a new sentence and revocation closes access", {
  skip:hasModels?false:"Optional local speech weights unavailable", timeout:180000,
}, async () => {
  const {createVoiceLabModel,ENROLLMENT_PROMPTS} = await import("../../scripts/voice_lab_model.mjs");
  const model = await createVoiceLabModel({neuralTone:false,referenceClassifier:false});
  const reads = [];
  try {
    for (const [promptId,text] of Object.entries(ENROLLMENT_PROMPTS)) {
      reads.push({promptId,...await model.renderPublicText(text,{mix:0.78})});
    }
    const requested={analysis:false,synthesis:true};
    await assert.rejects(model.fitReadings([reads[0],reads[0]],requested));
    await assert.rejects(model.fitReadings(reads,{analysis:false,synthesis:false}));
    const wrong=await model.fitReadings(reads.map((r,i)=>({...r,promptId:reads[1-i].promptId})),requested);
    assert.equal(wrong.profile,null);
    const missing = {...reads[1], samples:new Float32Array(reads[1].samples.length)};
    const partial = await model.fitReadings([reads[0],missing],{analysis:true,synthesis:true});
    assert.match(partial.analysis.reason,/Only one prompted reading passed/);
    assert.equal(partial.profile,null);
    const fitted=await model.fitReadings(reads,requested);
    assert.ok(fitted.profile);
    assert.equal(fitted.analysis,null);
    await assert.rejects(model.synthesizeText({}, "Bring the water."));
    await assert.rejects(model.synthesizeText(fitted.profile,"Not a valid <line>."));
    const generated=await model.synthesizeText(fitted.profile,"Please bring the blue cup.");
    assert.equal(generated.sampleRate,24000);
    assert.ok(generated.samples.length>10000);
    assert.ok(generated.samples.every(v=>Number.isFinite(v)&&Math.abs(v)<=1));
    generated.samples.fill(0);
    assert.equal(model.revoke(fitted.profile),true);
    await assert.rejects(model.synthesizeText(fitted.profile,"Please bring the blue cup."));
  } finally { for (const read of reads) read.samples.fill(0); await model.close(); }
});
