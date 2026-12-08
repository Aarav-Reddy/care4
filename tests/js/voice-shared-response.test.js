const assert = require("node:assert/strict");
const test = require("node:test");

async function filter(shapes) {
  const {fitResponse} = await import("../../scripts/voice_lab_response.mjs");
  function measure(shape) {
    const band = Float64Array.from({length:20}, (_, i) => shape * (i - 9.5));
    return {voiced:band, friction:band.slice(), voicedWeight:8, frictionWeight:8, sampleRate:24000};
  }
  return fitResponse(shapes.map(shape => [measure(shape), measure(0)])).voiced;
}

test("one atypical frequency response cannot set the six-reading filter", async () => {
  const neutral = await filter([0,0]);
  assert.deepEqual(await filter([12,0,0,0,0,0]), neutral);
  assert.deepEqual(await filter([12,-12,12,-12,12,-12]), neutral);
});

test("five consistent readings recover their response despite one opposing reading", async () => {
  const consistent = await filter([8,8]);
  const opposed = await filter([-8,8]);
  assert.ok(consistent.some((value, index) => Math.abs(value - opposed[index]) > 0.01));
  assert.deepEqual(await filter([-8,8,8,8,8,8]), consistent);
  assert.deepEqual(await filter([8,8,-8,8,8,8]), consistent);
});
