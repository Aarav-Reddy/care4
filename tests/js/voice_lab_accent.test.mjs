import assert from "node:assert/strict";
import test from "node:test";
import {
  ACCENT_PROMPTS, alignAccentWords, analyzeAccent, applyAccentPhones, combineAccentReadings,
} from "../../scripts/voice_lab_accent.mjs";

const symbols = ["", "", "", "", " ", ..."etaonihsrdlumwcfgypbvk'xjqz"];
function ctc(text) {
  const ids = [0, 0, ...Array.from(text).flatMap(c => [symbols.indexOf(c), symbols.indexOf(c), 0]), 0];
  const data = new Float32Array(ids.length * 32);
  ids.forEach((id, i) => { data[i * 32 + id] = 2; });
  return {dims: [1, ids.length, 32], data};
}
function sample(rows) {
  return {samples: new Float32Array(Math.ceil((0.03 + rows * 0.02) * 16000)), sampleRate: 16000};
}

test("both six-second prompts align to acoustic time and original public PCM", () => {
  for (const [id, prompt] of Object.entries(ACCENT_PROMPTS)) {
    const text = prompt.toLowerCase().slice(0, -1);
    const logits = ctc(text);
    const clip = sample(logits.dims[1]);
    const segments = alignAccentWords(clip, logits, id);
    assert.deepEqual(segments.map(s => s.word), text.split(" "));
    for (let i = 0; i < segments.length; i++) {
      const s = segments[i];
      assert.equal(s.index, i);
      assert.equal(s.samples.buffer, clip.samples.buffer);
      assert.ok(s.samples.length > 300);
      if (i) assert.equal(s.samples.byteOffset, segments[i - 1].samples.byteOffset + segments[i - 1].samples.byteLength);
    }
  }
});

test("wrong phrase, word order and nonfinite recognition scores cannot supply an alignment", () => {
  for (const text of ["please give me more time", "the last care needs more task", ""]) {
    const logits = ctc(text);
    assert.equal(alignAccentWords(sample(logits.dims[1]), logits, "soundcheck"), null);
  }
  const logits = ctc("the last task needs more care");
  logits.data[10] = NaN;
  assert.throws(() => alignAccentWords(sample(logits.dims[1]), logits, "soundcheck"));
});

test("one nearby spelling preserves only the other exact words in order", () => {
  const nearby = ctc("the last task needs more car");
  const kept = alignAccentWords(sample(nearby.dims[1]), nearby, "soundcheck");
  assert.deepEqual(kept.map(w => w.word), ["the", "last", "task", "needs", "more"]);
  for (const spoken of ["the past task needs more car", "the last task needs more medicine"]) {
    const other = ctc(spoken);
    assert.equal(alignAccentWords(sample(other.dims[1]), other, "soundcheck"), null);
  }
});

test("two vowel spellings require intact consonants and all remaining words in order", () => {
  const logits = ctc("the lost tosk needs more care");
  const segments = alignAccentWords(sample(logits.dims[1]), logits, "soundcheck");
  assert.deepEqual(segments.filter(w => w.alignment === "vowel_spelling").map(w => w.word), ["last", "task"]);
  for (const text of ["the lost mask needs more care", "the lost tosk need more care",
    "the lost tosk needs no care", "please ask for less time after lunch"]) {
    const altered = ctc(text);
    assert.equal(alignAccentWords(sample(altered.dims[1]), altered, text.startsWith("please") ? "soundcheck2" : "soundcheck"), null);
  }
});

test("CTC forced alignment only locates known synthetic reference words", () => {
  const logits = ctc("the lost tosk needs maw caa");
  const clip = sample(logits.dims[1]);
  assert.equal(alignAccentWords(clip, logits, "soundcheck"), null);
  const known = alignAccentWords(clip, logits, "soundcheck", {reference: true});
  assert.deepEqual(known.map(s => s.word), ["the", "last", "task", "needs", "more", "care"]);
  assert.ok(known.every(s => s.samples.length > 0));
});

function report(r, bath) {
  const values = pairs => pairs.map(([word, decision]) => ({word, decision}));
  return {features: [{id: "rhoticity", words: values(r)}, {id: "bath", words: values(bath)}]};
}
test("independent contrasts combine across distinct words and keep contradictory readings uncertain", () => {
  const first = report([["more", "r_absent"], ["care", null]], [["last", "short_a"], ["task", "short_a"]]);
  const second = report([["more", "r_present"], ["for", "r_absent"]], [["ask", "broad_a"], ["after", null]]);
  assert.deepEqual(combineAccentReadings([first, second]).settings, {});
  assert.deepEqual(combineAccentReadings([first, first]).settings, {bath: "short_a"});
  first.features[0].words[1].decision = "r_absent";
  assert.deepEqual(combineAccentReadings([first, second]).settings, {rhoticity: "r_absent"});
  for (const w of second.features[1].words) w.decision = "short_a";
  const both = combineAccentReadings([first, second]);
  assert.deepEqual(both.settings, {rhoticity: "r_absent", bath: "short_a"});
  assert.ok(both.features.every(f => f.words.length === 4));
});

test("accent pronunciation transfers to new words and respects lexical and linking context", () => {
  const settings = {rhoticity: "r_absent", bath: "broad_a"};
  // These words do not occur in the enrollment script.
  assert.equal(applyAccentPhones("glass", "ɡlˈæs", settings), "ɡlˈɑːs");
  assert.equal(applyAccentPhones("cat", "kˈæt", settings), "kˈæt");
  assert.equal(applyAccentPhones("start", "stˈɑɹt", settings), "stˈɑːt");
  assert.equal(applyAccentPhones("door", "dˈɔɹ", settings, "ɪz"), "dˈɔɹ");
  assert.equal(applyAccentPhones("red", "ɹˈɛd", settings), "ɹˈɛd");
  assert.equal(applyAccentPhones("tomorrow", "təmˈɑɹoʊ", settings), "təmˈɑɹoʊ");
  assert.equal(applyAccentPhones("answer", "ˈænsɚ", settings), "ˈɑːnsə");
  assert.equal(applyAccentPhones("answer", "ˈænsɚ", {}), "ˈænsɚ");
});

test("an unconfirmed reading abstains on every expected word and avoids rendering comparisons", async () => {
  const result = await analyzeAccent({}, "soundcheck2", {align: async () => null,
    render: () => { throw new Error("unexpected reference render"); }});
  assert.equal(result.status, "uncertain");
  assert.deepEqual(result.settings, {});
  assert.deepEqual(result.features.map(f => f.words.length), [2, 3]);
  assert.ok(result.features.flatMap(f => f.words).every(w => w.decision === null));
});

test("real feature extraction follows independently varied synthetic sound spectra across words", async () => {
  const words = ["the", "last", "task", "needs", "more", "care"];
  function reading(choices) {
    const length = 3200;
    const samples = new Float32Array(length * words.length);
    for (const [index, word] of words.entries()) {
      const hz = (["last", "task"].includes(word) && choices.bath === "broad_a") ? 430 :
        (["more", "care"].includes(word) && choices.rhoticity === "r_absent") ? 1120 : 730;
      for (let i = 0; i < length; i++) {
        samples[length * index + i] = 0.20 * Math.sin(2 * Math.PI * hz * i / 16000) +
          0.12 * Math.sin(2 * Math.PI * (2 * hz + 100) * i / 16000);
      }
    }
    return {samples, sampleRate: 16000};
  }
  const controls = [];
  const align = async clip => words.map((word, i) => ({word, index: i, sampleRate: 16000,
    samples: clip.samples.subarray(i * 3200, (i + 1) * 3200)}));
  for (const bath of ["short_a", "broad_a"]) {
    for (const rhoticity of ["r_present", "r_absent"]) {
      const clip = reading({bath, rhoticity});
      const out = await analyzeAccent(clip, "soundcheck", {align, render: async (_, s) => {
        const ref = reading(s);
        controls.push(ref);
        return ref;
      }});
      assert.deepEqual(out.settings, {rhoticity, bath});
    }
  }
  assert.ok(controls.every(clip => clip.samples.every(v => v === 0)));
});
