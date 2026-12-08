const assert = require("node:assert/strict");
const childProcess = require("node:child_process");
const {once} = require("node:events");
const {existsSync} = require("node:fs");
const {syncBuiltinESMExports} = require("node:module");
const path = require("node:path");
const test = require("node:test");

const assets = path.resolve(__dirname,"../../.care4/voice-models");
const installed = existsSync(path.join(assets,"openvoice-v2/checkpoint.pth")) &&
  existsSync(path.join(assets,"reference-runtime/bin/python"));

test("failed enrollment and withdrawal during conversion terminate the actual native child", {
  skip:installed?false:"Optional OpenVoice checkpoint and runtime unavailable", timeout:60000,
}, async context => {
  const {createToneConverter} = await import("../../scripts/voice_neural_tone.mjs");
  const spawn = childProcess.spawn;
  const children = [];
  // Capture only this test's child handles. Each invocation calls the real operating-system spawn.
  const tracker = context.mock.method(childProcess,"spawn",function(...args) {
    const child = spawn(...args);
    const observation = {child,closed:once(child,"close"),didClose:false};
    child.once("close", () => { observation.didClose = true; });
    children.push(observation);
    return child;
  });
  syncBuiltinESMExports();
  const recording = {sampleRate:16000,samples:Float32Array.from({length:16000},(_,i)=>
    0.2*Math.sin(2*Math.PI*180*i/16000))};
  let fitted;
  try {
    await assert.rejects(createToneConverter([recording,{...recording,samples:new Float32Array(0)}]));
    assert.equal(children.length,1);
    assert.equal(children[0].didClose,true);
    assert.deepEqual(await children[0].closed,[null,"SIGKILL"]);
    fitted = await createToneConverter([recording,recording]);
    assert.equal(children.length,2);
    const interrupted = fitted.convert(recording);
    const rejected = assert.rejects(interrupted);
    await fitted.close();
    await rejected;
    assert.equal(children[1].didClose,true);
    assert.deepEqual(await children[1].closed,[null,"SIGKILL"]);
    await assert.rejects(fitted.convert(recording));
  } finally {
    fitted?.close();
    for (const {child} of children) if (child.exitCode === null && child.signalCode === null) child.kill("SIGKILL");
    recording.samples.fill(0);
    tracker.mock.restore();
    syncBuiltinESMExports();
  }
});

test("a missing native interpreter reports failure after its process handles close", {timeout:10000}, async context => {
  const {createToneConverter} = await import("../../scripts/voice_neural_tone.mjs");
  const spawn = childProcess.spawn;
  const missing = path.join(assets,"no-such-voice-runtime-for-test");
  assert.equal(existsSync(missing),false);
  let didClose = false;
  const tracker = context.mock.method(childProcess,"spawn",function(_runtime,args,options) {
    const child = spawn(missing,args,options);
    child.once("close",() => { didClose = true; });
    return child;
  });
  syncBuiltinESMExports();
  const recording = {sampleRate:16000,samples:new Float32Array(16000)};
  try {
    await assert.rejects(createToneConverter([recording,recording]),/local voice conversion failed/i);
    assert.equal(didClose,true);
  } finally {
    tracker.mock.restore();
    syncBuiltinESMExports();
  }
});
