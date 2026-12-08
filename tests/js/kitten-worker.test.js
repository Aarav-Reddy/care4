const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const test = require("node:test");
const { prepareText } = require("../../static/js/kitten-worker.js");
const { AUDIBLE_DISCLOSURE } = require("../../static/js/synthetic-speech-core.js");

function catalog(name) {
  return JSON.parse(readFileSync(join(__dirname, "../../ontology/v1", name), "utf8"));
}

test("all published dialogue and the disclosure use supported model tokens", () => {
  const scenarios = catalog("scenario_ontology.json").templates;
  const variants = catalog("speech_presentation_variants.json").variants;
  const dialogue = new Set([AUDIBLE_DISCLOSURE]);
  for (const scenario of scenarios) {
    dialogue.add(scenario.initial_state_details.synthetic_dialogue);
    for (const turn of scenario.transitions) dialogue.add(turn.synthetic_response);
  }
  for (const variant of variants) dialogue.add(variant.rendered_visible_and_spoken_dialogue);
  assert.ok(dialogue.size >= 130);
  for (const line of dialogue) {
    const ids = prepareText(line);
    assert.equal(ids[0], 0n);
    assert.equal(ids.at(-1), 0n);
    assert.ok(ids.slice(1, -1).every((id) => id > 0n && id < 200n));
  }
});

test("stock model token IDs retain phonemes, stress, spaces and punctuation", () => {
  // 'a' is the unstressed schwa. Upstream splits punctuation into a separate token.
  assert.deepEqual(Array.from(prepareText("A.")), [0n, 83n, 16n, 4n, 0n]);
  assert.deepEqual(prepareText("Recipient’s"), prepareText("recipient's"));
  assert.notDeepEqual(prepareText("Wait."), prepareText("Wait?"));
  for (const text of ["", "  ", "?", "undefined", "Hello", "to <speak>", "care\nplan", "a".repeat(401)]) {
    assert.throws(() => prepareText(text));
  }
});

test("selected pronunciation changes only named words and softens only approved endings", () => {
  const {renderEnding} = require("../../static/js/kitten-worker.js");
  const style = "NON_RHOTIC.LONG.SOFT_ENDING";
  assert.notDeepEqual(prepareText("Before."), prepareText("Before.", style));
  assert.deepEqual(prepareText("Please wait."), prepareText("Please wait.", style));
  const broad = "BROAD_A.STANDARD.CLEAR";
  for (const word of ["After.", "Answer.", "Last.", "Task."]) {
    assert.notDeepEqual(prepareText(word), prepareText(word, broad));
  }
  assert.deepEqual(prepareText("Before."), prepareText("Before.", broad));
  const samples = Float32Array.from({length: 24000}, (_, i) => i % 2 ? -0.5 : 0.5);
  const softer = renderEnding(samples.slice(), "Give me a moment?", style);
  assert.equal(softer.length, samples.length + 5760);
  assert.equal(softer[17000], samples[17000]);
  assert.ok(Math.abs(softer[23999]) < 0.3);
  assert.equal(softer.at(-1), 0);
  assert.deepEqual(renderEnding(samples.slice(), "Please.", style), samples);
  assert.ok(Math.abs(renderEnding(samples.slice(), "Thank you for listening.", style)[23999]) < 0.3);
  const trailingSilence = new Float32Array(32000);
  trailingSilence.set(samples);
  const softened = renderEnding(trailingSilence, "Thank you for listening.", style);
  assert.ok(Math.abs(softened[23999]) < 0.3);
  assert.equal(softened[24000], 0);
  assert.equal(renderEnding(samples.slice(), "Could you give me a moment to finish?", style).length, 29760);
  assert.throws(() => prepareText("Before.", "unreviewed"));
});
