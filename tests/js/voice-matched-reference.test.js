const assert = require("node:assert/strict");
const {existsSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const root=path.resolve(__dirname,"../../.care4/voice-models");
const installed=["reference-runtime/bin/python","openvoice-v2/checkpoint.pth"].every(name=>existsSync(path.join(root,name)));

test("the offline control equals the product converter on the same signal",{
  skip:installed?false:"Optional native converter unavailable",timeout:80000,
},async()=>{
  const {convertMatchedTrial}=await import("../../scripts/benchmark_reference_delta.mjs");
  const {createToneConverter}=await import("../../scripts/voice_neural_tone.mjs");
  const tone=hz=>({sampleRate:16000,samples:Float32Array.from({length:8000},(_,i)=>
    .2*Math.sin(2*Math.PI*hz*i/16000)+.08*Math.sin(4*Math.PI*hz*i/16000))});
  const targets=[tone(160),tone(180),tone(201)];
  const matched=[tone(145),tone(165),tone(186)];
  const source=tone(194);
  const converted=await convertMatchedTrial(targets,matched,[source]);
  const control=await createToneConverter(targets);
  try {
    const actual=await control.convert(source);
    assert.deepEqual(converted.baseline[0].samples,actual.samples);
    assert.equal(converted.candidate[0].samples.length,actual.samples.length);
    assert.ok(converted.candidate[0].samples.every(x=>Number.isFinite(x)&&Math.abs(x)<=1));
    assert.equal(converted.fit.pairs,3);
    actual.samples.fill(0);
  } finally {
    for(const audio of [...targets,...matched,source,...converted.baseline,...converted.candidate]) audio.samples.fill(0);
    await control.close();
  }
});
