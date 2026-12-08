// Feed fixed public test audio to the production microphone worklet in native-size frames.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import vm from "node:vm";

const worklet = await readFile(new URL("../static/js/candidate-pcm-worklet.js", import.meta.url), "utf8");

export function capturePublicFixture(audio, sampleRate, gain = 1) {
  assert.ok(Number.isInteger(sampleRate) && sampleRate >= 16000 && sampleRate <= 192000);
  assert.ok(audio.samples instanceof Float32Array && audio.samples.length > 0);
  assert.ok(Number.isFinite(audio.sampleRate) && audio.sampleRate > 0);
  assert.ok(Number.isFinite(gain) && gain > 0);
  let Processor;
  let result;
  class ProcessorBase {
    constructor() { this.port = {postMessage: pcm => { result = pcm; }}; }
  }
  vm.runInNewContext(worklet, {sampleRate, AudioWorkletProcessor: ProcessorBase, Float32Array,
    registerProcessor: (name, implementation) => {
      assert.equal(name, "care4-candidate-microphone");
      Processor = implementation;
    }});
  const processor = new Processor({processorOptions: {maxSeconds: 6}});
  const frameSize = 128;
  const length = Math.floor(audio.samples.length * sampleRate / audio.sampleRate);
  assert.ok(length > 0 && length <= sampleRate * 6);
  for (let offset = 0; offset < length; offset += frameSize) {
    const frame = new Float32Array(Math.min(frameSize, length - offset));
    for (let i = 0; i < frame.length; i++) {
      const source = (offset + i) * audio.sampleRate / sampleRate;
      const index = Math.floor(source);
      const fraction = source - index;
      const next = Math.min(index + 1, audio.samples.length - 1);
      frame[i] = gain * ((1 - fraction) * audio.samples[index] + fraction * audio.samples[next]);
    }
    assert.equal(processor.process([[frame]]), offset + frame.length < sampleRate * 6);
    frame.fill(0);
  }
  processor.port.onmessage({data: "finish"});
  assert.ok(result instanceof Float32Array);
  assert.ok(Math.abs(result.length - length * 16000 / sampleRate) <= 2);
  return result;
}
