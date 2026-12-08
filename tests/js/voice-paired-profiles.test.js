const assert = require("node:assert/strict");
const childProcess = require("node:child_process");
const {createHash} = require("node:crypto");
const {existsSync} = require("node:fs");
const {syncBuiltinESMExports} = require("node:module");
const path = require("node:path");
const test = require("node:test");

const assets = path.resolve(__dirname, "../../.care4/voice-models");
const native = ["openvoice-v2/checkpoint.pth","reference-runtime/bin/python"]
  .every(name => existsSync(path.join(assets,name)));

function assertSameWave(actual, expected) {
  assert.equal(actual.sampleRate,expected.sampleRate);
  assert.equal(actual.samples.length,expected.samples.length);
  const digest=x=>createHash("sha256").update(x.samples).digest("hex");
  assert.equal(digest(actual),digest(expected));
}

test("one native worker reproduces each independently fitted converter and cancels both on close", {
  skip:native ? false : "Optional local converter unavailable",timeout:120000,
}, async context => {
  const {createToneConverter} = await import("../../scripts/voice_neural_tone.mjs");
  const tone = (x) => ({sampleRate:16000,samples:Float32Array.from({length:9000},(_,i) =>
    0.21*Math.sin(2*Math.PI*(114+x*42)*i/16000)+0.12*Math.sin(2*Math.PI*(420+x*31)*i/16000))});
  const takes = [tone(1),tone(2),tone(6),tone(7),tone(8)], challenge=tone(4);
  const expected = [];
  for (const group of [takes.slice(0,2), takes]) {
    const model = await createToneConverter(group);
    try { expected.push(await model.convert(challenge)); } finally { await model.close(); }
  }
  const children = [], spawn=childProcess.spawn;
  const spy = context.mock.method(childProcess,"spawn",(...args) => {
    const child=spawn(...args);
    children.push(child);
    return child;
  });
  syncBuiltinESMExports();
  let pair;
  try {
    pair = await createToneConverter(takes,"consensus",null,true);
    const standard=await pair.standard.convert(challenge);
    const extended=await pair.convert(challenge);
    assertSameWave(standard,expected[0]);
    assertSameWave(extended,expected[1]);
    assert.ok(extended.samples.some((value,i) => Math.abs(value-standard.samples[i])>0.001));
    const onGoing=assert.rejects(pair.convert(challenge));
    await pair.standard.close();
    await onGoing;
    assert.equal(children.length,1);
    assert.equal(children[0].signalCode,"SIGKILL");
    await assert.rejects(pair.convert(challenge));
    await assert.rejects(pair.standard.convert(challenge));
  } finally {
    await pair?.close();
    spy.mock.restore();
    syncBuiltinESMExports();
  }
});
