"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const core = require("../../static/js/synthetic-speech-core.js");

class FakeEventTarget {
  constructor() {
    this.listeners = new Map();
  }

  addEventListener(name, callback) {
    const callbacks = this.listeners.get(name) || [];
    callbacks.push(callback);
    this.listeners.set(name, callbacks);
  }

  removeEventListener(name, callback) {
    this.listeners.set(
      name,
      (this.listeners.get(name) || []).filter((item) => item !== callback),
    );
  }

  emit(name, event = {}) {
    for (const callback of [...(this.listeners.get(name) || [])]) {
      callback(event);
    }
  }
}

class FakeUtterance extends FakeEventTarget {
  constructor(text) {
    super();
    this.text = text;
    this.voice = null;
    this.lang = "";
    this.rate = 1;
    this.volume = 1;
    this.pitch = 1;
  }
}

class FakeSynthesis extends FakeEventTarget {
  constructor(voices = []) {
    super();
    this.voices = voices;
    this.spoken = [];
    this.cancelCount = 0;
    this.pauseCount = 0;
    this.resumeCount = 0;
  }

  getVoices() {
    return this.voices;
  }

  speak(utterance) {
    this.spoken.push(utterance);
  }

  cancel() {
    this.cancelCount += 1;
  }

  pause() {
    this.pauseCount += 1;
  }

  resume() {
    this.resumeCount += 1;
  }
}

class FakeTimers {
  constructor() {
    this.clock = 1000;
    this.nextId = 1;
    this.pending = new Map();
    this.scheduledDelays = [];
    this.cleared = [];
  }

  setTimeout(callback, delay) {
    const identifier = this.nextId++;
    this.pending.set(identifier, {callback, delay});
    this.scheduledDelays.push(delay);
    return identifier;
  }

  clearTimeout(identifier) {
    this.cleared.push(identifier);
    this.pending.delete(identifier);
  }

  now() {
    return this.clock;
  }

  runNext() {
    const entry = [...this.pending.entries()][0];
    assert.ok(entry, "expected a pending timer");
    const [identifier, item] = entry;
    this.pending.delete(identifier);
    this.clock += item.delay;
    item.callback();
  }
}

function localVoice(name = "Generic Local", lang = "en-US") {
  return {name, lang, localService: true};
}

function remoteVoice(name = "Remote", lang = "en-US") {
  return {name, lang, localService: false};
}

function validPlan(overrides = {}) {
  const plan = {
    schema_version: "2.0",
    rendered_display_dialogue: "Hello friend. Please sit.",
    language: "en-US",
    rate: 0.9,
    volume: 1,
    chunks: [
      {text: "Hello friend.", pause_after_ms: 350},
      {text: "Please sit.", pause_after_ms: 0},
    ],
    response_latency_ms: 600,
    repetition: {
      frequency: "NONE",
      maximum_repetitions: 0,
      applied_repetitions: 0,
      repeated_text: null,
    },
    communication_style_profile_version: 2,
    scenario_version: "1.0",
    policy_version: "1.0",
    deterministic_seed: 42,
    derivation_id: "a".repeat(64),
    disclosure_required: true,
    selected_variant_id: null,
    selected_variant_version: null,
    catalog_version: "1.0",
    base_dialogue_digest: "b".repeat(64),
    rendered_dialogue_digest: "c".repeat(64),
    fallback_reason: "NO_APPLICABLE_PUBLISHED_VARIANT",
  };
  return {...plan, ...overrides};
}

function harness({plan = validPlan(), voices = [localVoice()], visibleText} = {}) {
  const synthesis = new FakeSynthesis(voices);
  const timers = new FakeTimers();
  const statuses = [];
  const states = [];
  const controller = core.createSyntheticSpeechController({
    plan,
    visibleText:
      visibleText === undefined ? plan.rendered_display_dialogue : visibleText,
    synthesis,
    Utterance: FakeUtterance,
    timers: {
      clearTimeout: timers.clearTimeout.bind(timers),
      now: timers.now.bind(timers),
      setTimeout: timers.setTimeout.bind(timers),
    },
    setStatus: (message) => statuses.push(message),
    onState: (state) => states.push(state),
  });
  return {controller, synthesis, timers, statuses, states};
}

test("browser JSON Schema and executable plan boundary have identical root keys and seed bound", () => {
  const schema = JSON.parse(
    fs.readFileSync(
      path.join(
        __dirname,
        "../../schemas/v1/synthetic-utterance-browser-plan.schema.json",
      ),
      "utf8",
    ),
  );
  assert.deepEqual([...schema.required].sort(), [...core.PLAN_KEYS].sort());
  assert.deepEqual(
    Object.keys(schema.properties).sort(),
    [...core.PLAN_KEYS].sort(),
  );
  assert.equal(
    schema.properties.deterministic_seed.maximum,
    core.MAX_SAFE_SEED,
  );
  assert.equal(schema.properties.rate.minimum, 0.75);
  assert.equal(schema.properties.rate.maximum, 1.25);
  assert.equal(schema.properties.chunks.maxItems, 32);
  assert.equal(
    schema.properties.chunks.items.properties.pause_after_ms.maximum,
    3000,
  );
});

test("speech API unavailable and malformed dependencies fail closed", () => {
  const plan = validPlan();
  assert.equal(
    core.createSyntheticSpeechController({
      plan,
      visibleText: plan.rendered_display_dialogue,
      synthesis: null,
      Utterance: FakeUtterance,
      timers: new FakeTimers(),
    }),
    null,
  );
});

test("empty and remote-only voice inventories remain unavailable", () => {
  for (const voices of [[], [remoteVoice()]]) {
    const {controller, synthesis} = harness({voices});
    assert.ok(controller);
    controller.textOnly(false);
    assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
    assert.equal(controller.play(), false);
    assert.equal(synthesis.spoken.length, 0);
  }
});

test("delayed voiceschanged activates only a newly reported local voice", () => {
  const {controller, synthesis} = harness({voices: []});
  controller.textOnly(false);
  assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
  synthesis.voices = [remoteVoice(), localVoice()];
  synthesis.emit("voiceschanged");
  assert.equal(controller.getSnapshot().selectedVoiceAvailable, true);
  assert.equal(synthesis.spoken.length, 0, "voice discovery must never autoplay");
});

test("mixed inventories reject remote voices and select a deterministic local voice", () => {
  const alpha = localVoice("Alpha");
  const zulu = localVoice("Zulu");
  assert.equal(
    core.selectLocalVoice([zulu, remoteVoice("A Remote"), alpha], "en-US"),
    alpha,
  );
  assert.equal(
    core.selectLocalVoice([remoteVoice()], "en-US"),
    null,
  );
  assert.equal(
    core.selectLocalVoice([localVoice("<Injected>")], "en-US"),
    null,
  );
  assert.equal(
    core.selectLocalVoice([{lang: "en-US", localService: true}], "en-US"),
    null,
  );
});

test("BCP 47 matching is case-insensitive and uses bounded canonical form", () => {
  for (const [input, canonical] of [
    ["en-US", "en-US"],
    ["en-us", "en-US"],
    ["EN-us", "en-US"],
    ["zh-hant-tw", "zh-Hant-TW"],
    ["ZH-HANT-TW", "zh-Hant-TW"],
    ["sr-Latn-rs", "sr-Latn-RS"],
  ]) {
    assert.equal(core.canonicalizeLanguageTag(input), canonical);
    assert.ok(core.validatePlan(validPlan({language: input})));
  }
  for (const malformed of [
    "",
    "en_US",
    "en--US",
    "english",
    "-en",
    "en-US-",
    "en-12",
    "KK",
    "ſſ",
    "en-KK",
  ]) {
    assert.equal(core.canonicalizeLanguageTag(malformed), null);
    assert.equal(core.validatePlan(validPlan({language: malformed})), null);
    assert.equal(
      core.selectLocalVoice([localVoice("Malformed", malformed)], "en-US"),
      null,
    );
  }
});

test("exact-language selection precedes stable case-insensitive primary fallback", () => {
  const exact = localVoice("Zulu", "en-US");
  const primary = localVoice("Alpha", "en-GB");
  assert.equal(core.selectLocalVoice([primary, exact], "EN-us"), exact);
  assert.equal(core.selectLocalVoice([primary], "en-us"), primary);
  assert.equal(core.selectLocalVoice([localVoice("French", "fr-FR")], "en-US"), null);
});

test("local selection deduplicates references and rejects a distinct ambiguous key independent of array order", () => {
  const repeated = localVoice("Generic Local", "en-us");
  assert.equal(
    core.selectLocalVoice([repeated, repeated, repeated], "EN-US"),
    repeated,
  );

  const first = localVoice("Generic Local", "en-US");
  const second = localVoice("Generic Local", "EN-us");
  for (const inventory of [
    [first, second],
    [second, first],
  ]) {
    const result = core.selectLocalVoiceResult(inventory, "en-US");
    assert.equal(result.voice, null);
    assert.equal(result.reason, "AMBIGUOUS_LOCAL_VOICE");
    assert.equal(core.selectLocalVoice(inventory, "en-US"), null);
  }
});

test("remote duplicates never make one local voice ambiguous and source order is not a tiebreak", () => {
  const alpha = localVoice("Alpha", "en-US");
  const remoteA = remoteVoice("Alpha", "en-US");
  const remoteB = remoteVoice("Alpha", "EN-us");
  assert.equal(
    core.selectLocalVoice([remoteA, alpha, remoteB], "en-US"),
    alpha,
  );
  const bravo = localVoice("Bravo", "en-US");
  assert.equal(core.selectLocalVoice([bravo, alpha], "en-US"), alpha);
  assert.equal(core.selectLocalVoice([alpha, bravo], "en-US"), alpha);
});

test("voice names use bounded NFC keys and voiceURI is never accessed", () => {
  const composed = localVoice("Café", "en-US");
  const decomposed = localVoice("Cafe\u0301", "EN-us");
  assert.equal(
    core.selectLocalVoiceResult([composed, decomposed], "en-us").reason,
    "AMBIGUOUS_LOCAL_VOICE",
  );
  const unique = localVoice("Plain Local", "en-US");
  Object.defineProperty(unique, "voiceURI", {
    get() {
      throw new Error("voiceURI must not be read");
    },
  });
  assert.equal(core.selectLocalVoice([unique], "en-US"), unique);
  const malformed = {};
  Object.defineProperty(malformed, "localService", {
    get() {
      throw new Error("malformed voice metadata");
    },
  });
  assert.equal(core.selectLocalVoice([malformed], "en-US"), null);
});

test("voice disappearance before playback fails closed", () => {
  const {controller, synthesis} = harness();
  controller.textOnly(false);
  synthesis.voices = [];
  assert.equal(controller.play(), false);
  assert.equal(synthesis.spoken.length, 0);
  assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
  assert.equal(controller.getSnapshot().textOnly, true);
});

test("voice ambiguity appearing while idle returns the controller to text-only", () => {
  const {controller, synthesis} = harness();
  controller.textOnly(false);
  synthesis.voices = [
    localVoice("Generic Local", "en-US"),
    localVoice("Generic Local", "en-us"),
  ];
  synthesis.emit("voiceschanged");
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
  assert.equal(
    controller.getSnapshot().voiceUnavailableReason,
    "AMBIGUOUS_LOCAL_VOICE",
  );
  assert.equal(synthesis.spoken.length, 0);
});

test("delayed initial ambiguity forces text-only without a prior selection", () => {
  const {controller, synthesis} = harness({voices: []});
  controller.textOnly(false);
  synthesis.voices = [
    localVoice("Generic Local", "en-US"),
    localVoice("Generic Local", "EN-us"),
  ];

  synthesis.emit("voiceschanged");

  assert.equal(controller.getSnapshot().state, "stopped");
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
  assert.equal(
    controller.getSnapshot().voiceUnavailableReason,
    "AMBIGUOUS_LOCAL_VOICE",
  );
  assert.ok(synthesis.cancelCount > 0);
});

test("voice disappearance during playback cancels active output", () => {
  const {controller, synthesis} = harness();
  controller.textOnly(false);
  assert.equal(controller.play(), true);
  assert.equal(synthesis.spoken.length, 1);
  synthesis.voices = [];
  synthesis.emit("voiceschanged");
  assert.equal(controller.getSnapshot().state, "error");
  assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.ok(synthesis.cancelCount > 0);
});

test("a selected voice becoming remote or malformed fails closed while idle", () => {
  for (const mutate of [
    (voice) => {
      voice.localService = false;
    },
    (voice) => {
      voice.lang = "not_a_language";
    },
    (voice) => {
      voice.name = "<Injected>";
    },
  ]) {
    const initial = localVoice("Generic Local", "en-US");
    const {controller, synthesis} = harness({voices: [initial]});
    mutate(initial);
    synthesis.emit("voiceschanged");
    assert.equal(controller.getSnapshot().state, "stopped");
    assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
    assert.equal(controller.getSnapshot().textOnly, true);
    assert.ok(synthesis.cancelCount > 0);
  }
});

test("a selected voice becoming remote, malformed, or unreadable cancels playback", () => {
  const mutations = [
    (voice) => {
      voice.localService = false;
    },
    (voice) => {
      voice.lang = "not_a_language";
    },
    (voice) => {
      voice.name = "<Injected>";
    },
    (voice) => {
      Object.defineProperty(voice, "localService", {
        get() {
          throw new Error("voice metadata became unreadable");
        },
      });
    },
  ];
  for (const mutate of mutations) {
    const initial = localVoice("Generic Local", "en-US");
    const {controller, synthesis} = harness({voices: [initial]});
    controller.textOnly(false);
    assert.equal(controller.play(), true);
    mutate(initial);
    synthesis.emit("voiceschanged");
    assert.equal(controller.getSnapshot().state, "error");
    assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
    assert.equal(controller.getSnapshot().textOnly, true);
    assert.ok(synthesis.cancelCount > 0);
  }
});

test("ambiguity appearing on voiceschanged cancels playback into text-only mode", () => {
  const initial = localVoice("Generic Local", "en-US");
  const {controller, synthesis} = harness({voices: [initial]});
  controller.textOnly(false);
  assert.equal(controller.play(), true);
  synthesis.voices = [
    localVoice("Generic Local", "en-US"),
    localVoice("Generic Local", "EN-us"),
  ];
  synthesis.emit("voiceschanged");
  assert.equal(controller.getSnapshot().state, "error");
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.equal(
    controller.getSnapshot().voiceUnavailableReason,
    "AMBIGUOUS_LOCAL_VOICE",
  );
  assert.ok(synthesis.cancelCount > 0);
});

test("ambiguity appearing between chunks is rejected even without voiceschanged", () => {
  const initial = localVoice("Generic Local", "en-US");
  const {controller, synthesis, timers} = harness({voices: [initial]});
  controller.textOnly(false);
  controller.play();
  synthesis.spoken[0].emit("end");
  synthesis.voices = [
    localVoice("Generic Local", "en-US"),
    localVoice("Generic Local", "en-US"),
  ];
  timers.runNext();
  assert.equal(controller.getSnapshot().state, "error");
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.equal(synthesis.spoken.length, 1);
});

test("a unique replacement object with the same canonical key remains eligible", () => {
  const initial = localVoice("Generic Local", "en-us");
  const {controller, synthesis, timers} = harness({voices: [initial]});
  controller.textOnly(false);
  controller.play();
  const replacement = localVoice("Generic Local", "EN-US");
  synthesis.voices = [replacement];
  synthesis.emit("voiceschanged");
  assert.notEqual(controller.getSnapshot().state, "error");
  synthesis.spoken[0].emit("end");
  timers.runNext();
  assert.equal(synthesis.spoken[1].voice, replacement);
  assert.equal(synthesis.spoken[1].lang, "en-US");
});

test("strict plan validator rejects malformed plans and every unsafe seed form", () => {
  assert.ok(core.validatePlan(validPlan({deterministic_seed: 0})));
  assert.ok(core.validatePlan(validPlan({deterministic_seed: 1})));
  assert.ok(
    core.validatePlan(validPlan({deterministic_seed: core.MAX_SAFE_SEED})),
  );
  for (const deterministic_seed of [
    core.MAX_SAFE_SEED + 1,
    true,
    "42",
    -1,
    1.5,
  ]) {
    assert.equal(core.validatePlan(validPlan({deterministic_seed})), null);
  }
  assert.equal(core.validatePlan({...validPlan(), unexpected: true}), null);
  assert.equal(core.validatePlan(validPlan({schema_version: "1.0"})), null);
  assert.ok(
    core.validatePlan(
      validPlan({
        selected_variant_id: "ordinary_brief_friend",
        selected_variant_version: "1.0",
        fallback_reason: null,
      }),
    ),
  );
  assert.equal(
    core.validatePlan(
      validPlan({
        selected_variant_id: "ordinary_brief_friend",
        selected_variant_version: null,
        fallback_reason: null,
      }),
    ),
    null,
  );
});

test("Node JSON parsing preserves safe seeds and rejects an unsafe parsed seed", () => {
  for (const deterministic_seed of [0, 1, core.MAX_SAFE_SEED]) {
    const parsed = JSON.parse(
      JSON.stringify(validPlan({deterministic_seed})),
    );
    assert.equal(parsed.deterministic_seed, deterministic_seed);
    assert.ok(core.validatePlan(parsed));
  }
  const unsafe = JSON.parse(
    JSON.stringify(
      validPlan({deterministic_seed: core.MAX_SAFE_SEED + 1}),
    ),
  );
  assert.equal(Number.isSafeInteger(unsafe.deterministic_seed), false);
  assert.equal(core.validatePlan(unsafe), null);
});

test("plain-text contract rejects markup, entities, controls, and lone surrogates", () => {
  const rejected = [
    "<speak>Hello</speak>",
    '<prosody rate="2">fast</prosody>',
    "<script>alert(1)</script>",
    "<style>p{}</style>",
    "<!DOCTYPE speak>",
    "<?xml version=\"1.0\"?>",
    "1 < 2 > 1",
    "&lt;speak&gt;",
    "bad\u0000text",
    "bad\ud800text",
  ];
  for (const text of rejected) {
    assert.equal(
      core.validatePlan(
        validPlan({
          rendered_display_dialogue: text,
          chunks: [{text, pause_after_ms: 0}],
        }),
      ),
      null,
      text,
    );
  }
  for (const text of [
    "مرحباً يا صديقي…",
    "שלום, חבר.",
    "Bonjour — asseyez-vous.",
  ]) {
    assert.ok(
      core.validatePlan(
        validPlan({
          rendered_display_dialogue: text,
          chunks: [{text, pause_after_ms: 0}],
        }),
      ),
    );
  }
});

test("candidate rate override is bounded and applied to disclosure and dialogue", () => {
  const {controller, synthesis, timers} = harness();
  controller.textOnly(false);
  assert.equal(controller.setRate(1.2), 1.2);
  controller.play();
  assert.equal(synthesis.spoken[0].rate, 1.2);
  synthesis.spoken[0].emit("end");
  timers.runNext();
  assert.equal(synthesis.spoken[1].rate, 1.2);
  assert.equal(controller.setRate(99), 0.9);
});

test("response latency, chunk order, and between-chunk pause are scheduled", () => {
  const {controller, synthesis, timers} = harness();
  controller.textOnly(false);
  controller.play();
  assert.equal(synthesis.spoken[0].text, core.AUDIBLE_DISCLOSURE);
  synthesis.spoken[0].emit("end");
  assert.deepEqual(timers.scheduledDelays, [600]);
  timers.runNext();
  assert.equal(synthesis.spoken[1].text, "Hello friend.");
  synthesis.spoken[1].emit("end");
  assert.deepEqual(timers.scheduledDelays, [600, 350]);
  timers.runNext();
  assert.equal(synthesis.spoken[2].text, "Please sit.");
  synthesis.spoken[2].emit("end");
  assert.equal(controller.getSnapshot().state, "completed");
});

test("distinct bounded clause and sentence pauses preserve their plan order", () => {
  const plan = validPlan({
    rendered_display_dialogue: "Yes, friend. Please sit.",
    chunks: [
      {text: "Yes,", pause_after_ms: 120},
      {text: "friend.", pause_after_ms: 480},
      {text: "Please sit.", pause_after_ms: 0},
    ],
  });
  const {controller, synthesis, timers} = harness({plan});
  controller.textOnly(false);
  controller.play();
  synthesis.spoken[0].emit("end");
  timers.runNext();
  synthesis.spoken[1].emit("end");
  timers.runNext();
  synthesis.spoken[2].emit("end");
  timers.runNext();
  assert.deepEqual(timers.scheduledDelays, [600, 120, 480]);
  assert.deepEqual(
    synthesis.spoken.slice(1).map((utterance) => utterance.text),
    ["Yes,", "friend.", "Please sit."],
  );
});

test("bounded repetition must already be visible in exact spoken chunk order", () => {
  const text = "Are we leaving? Are we leaving?";
  const plan = validPlan({
    rendered_display_dialogue: text,
    chunks: [
      {text: "Are we leaving?", pause_after_ms: 250},
      {text: "Are we leaving?", pause_after_ms: 0},
    ],
    repetition: {
      frequency: "OCCASIONAL",
      maximum_repetitions: 1,
      applied_repetitions: 1,
      repeated_text: "Are we leaving?",
    },
  });
  assert.ok(core.validatePlan(plan));
  assert.equal(
    core.validatePlan({
      ...plan,
      repetition: {...plan.repetition, applied_repetitions: 4},
    }),
    null,
  );
});

test("visible dialogue must exactly equal the text assembled for speech", () => {
  const plan = validPlan();
  assert.equal(harness({plan, visibleText: "Different"}).controller, null);
  assert.equal(
    core.validatePlan({...plan, rendered_display_dialogue: "Hello friend.Please sit."}),
    null,
  );
  const {controller, synthesis, timers} = harness({plan});
  controller.textOnly(false);
  controller.play();
  synthesis.spoken[0].emit("end");
  timers.runNext();
  synthesis.spoken[1].emit("end");
  timers.runNext();
  assert.equal(
    synthesis.spoken.slice(1).map((utterance) => utterance.text).join(" "),
    plan.rendered_display_dialogue,
  );
});

test("play is explicit and pause/resume work during latency and speech", () => {
  const {controller, synthesis, timers} = harness();
  assert.equal(synthesis.spoken.length, 0);
  controller.textOnly(false);
  assert.equal(synthesis.spoken.length, 0);
  controller.play();
  synthesis.spoken[0].emit("end");
  assert.equal(controller.pause(), true);
  assert.equal(controller.getSnapshot().state, "paused-waiting");
  assert.equal(controller.resume(), true);
  timers.runNext();
  assert.equal(controller.pause(), true);
  assert.equal(synthesis.pauseCount, 1);
  assert.equal(controller.resume(), true);
  assert.equal(synthesis.resumeCount, 1);
});

test("stop and replay cancel timers and restart without replaying disclosure", () => {
  const {controller, synthesis, timers} = harness();
  controller.textOnly(false);
  controller.play();
  synthesis.spoken[0].emit("end");
  assert.equal(timers.pending.size, 1);
  controller.stop();
  assert.equal(timers.pending.size, 0);
  assert.equal(controller.getSnapshot().state, "stopped");
  controller.replay();
  assert.equal(timers.pending.size, 1, "disclosure is spoken only before first turn");
});

test("mute and text-only switches cancel and never become assessment data", () => {
  const {controller, synthesis} = harness();
  controller.textOnly(false);
  controller.play();
  controller.mute(true);
  assert.equal(controller.getSnapshot().muted, true);
  assert.equal(controller.getSnapshot().state, "stopped");
  controller.mute(false);
  controller.play();
  controller.textOnly(true);
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.equal(controller.getSnapshot().state, "stopped");
  assert.ok(synthesis.cancelCount >= 2);
});

test("visibility, navigation, form/logout, and scenario transitions cancel timers", () => {
  const {controller, synthesis, timers} = harness();
  controller.textOnly(false);
  controller.play();
  synthesis.spoken[0].emit("end");
  assert.equal(timers.pending.size, 1);
  for (const reason of [
    "visibility loss",
    "pagehide",
    "navigation",
    "form submission/logout",
    "scenario transition",
  ]) {
    controller.lifecycleCancel(reason);
    assert.equal(timers.pending.size, 0);
  }
});

test("revocation locks the current plan until the server grants new access", () => {
  const {controller, synthesis} = harness();
  controller.textOnly(false);
  controller.play();
  controller.revoke();
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.equal(controller.getSnapshot().state, "stopped");
  controller.textOnly(false);
  synthesis.emit("voiceschanged");
  assert.equal(controller.play(), false);
  assert.equal(controller.replay(), false);
  assert.equal(controller.getSnapshot().revoked, true);
  assert.equal(controller.getSnapshot().textOnly, true);
  assert.equal(synthesis.spoken.length, 1);
});

test("JavaScript error during playback stops the utterance", () => {
  const {controller, synthesis} = harness();
  controller.textOnly(false);
  controller.play();
  controller.fatalError();
  assert.equal(controller.getSnapshot().state, "error");
  assert.ok(synthesis.cancelCount >= 2);
});

test("utterance errors cancel playback and leave text authoritative", () => {
  const {controller, synthesis} = harness();
  controller.textOnly(false);
  controller.play();
  synthesis.spoken[0].emit("error");
  assert.equal(controller.getSnapshot().state, "error");
  assert.equal(controller.getSnapshot().selectedVoiceAvailable, false);
});

test("pure speech core performs no network, capture, storage, or audio-object operation", () => {
  let forbiddenCalls = 0;
  const forbidden = () => {
    forbiddenCalls += 1;
    throw new Error("forbidden global called");
  };
  const previous = {
    fetch: globalThis.fetch,
    WebSocket: globalThis.WebSocket,
    XMLHttpRequest: globalThis.XMLHttpRequest,
    MediaRecorder: globalThis.MediaRecorder,
    localStorage: globalThis.localStorage,
    Audio: globalThis.Audio,
  };
  Object.assign(globalThis, {
    fetch: forbidden,
    WebSocket: forbidden,
    XMLHttpRequest: forbidden,
    MediaRecorder: forbidden,
    localStorage: {setItem: forbidden},
    Audio: forbidden,
  });
  try {
    const {controller, synthesis} = harness();
    controller.textOnly(false);
    controller.play();
    synthesis.spoken[0].emit("error");
    assert.equal(forbiddenCalls, 0);
  } finally {
    Object.assign(globalThis, previous);
  }
});

function browserSpeechPage({withModel = false, withDevice = true, modelRoot = "/local-voice/"} = {}) {
  class Element extends FakeEventTarget {
    constructor(attributes = {}) {
      super();
      this.attributes = attributes;
      this.checked = false;
      this.disabled = false;
      this.textContent = "";
      this.value = "1";
    }

    getAttribute(name) {
      return this.attributes[name] ?? null;
    }

    closest(selector) {
      return selector === "a[href]" && this.attributes.href ? this : null;
    }
  }
  const status = new Element();
  const display = new Element();
  display.textContent = validPlan().rendered_display_dialogue;
  const textOnly = new Element();
  textOnly.checked = true;
  const mute = new Element();
  const rate = new Element();
  const rateOutput = new Element();
  const engine = new Element();
  engine.options = [{}, {}];
  const actionNames = ["play", "pause", "resume", "stop", "replay"];
  const actionButtons = Object.fromEntries(
    actionNames.map((name) => [
      name,
      new Element({"data-synthetic-speech-action": name}),
    ]),
  );
  const root = new Element({
    "data-synthetic-speech-plan-id": "plan",
    "data-open-voice-root": withModel ? modelRoot : null,
  });
  root.querySelector = (selector) =>
    ({
      "[data-synthetic-speech-status]": status,
      '[data-synthetic-speech-control="text-only"]': textOnly,
      '[data-synthetic-speech-control="mute"]': mute,
      '[data-synthetic-speech-control="rate"]': rate,
      "[data-synthetic-speech-rate-output]": rateOutput,
      "[data-synthetic-speech-engine]": withModel ? engine : null,
    })[selector] || null;
  root.querySelectorAll = () => Object.values(actionButtons);
  const planElement = new Element({type: "application/json"});
  planElement.textContent = JSON.stringify(validPlan());
  const document = new FakeEventTarget();
  document.hidden = false;
  document.querySelector = (selector) =>
    selector === "[data-synthetic-speech-controller]"
      ? root
      : selector === "[data-synthetic-speech-display]"
        ? display
        : null;
  document.getElementById = (identifier) =>
    identifier === "plan" ? planElement : null;
  const synthesis = new FakeSynthesis([localVoice()]);
  const modelSynthesis = new FakeSynthesis([localVoice()]);
  let modelFailure;
  let modelActivations = 0;
  const timers = new FakeTimers();
  const channels = [];
  class FakeBroadcastChannel extends FakeEventTarget {
    constructor(name) {
      super();
      this.name = name;
      this.closed = false;
      channels.push(this);
    }

    close() {
      this.closed = true;
    }
  }
  const window = new FakeEventTarget();
  Object.assign(window, {
    BroadcastChannel: FakeBroadcastChannel,
    Date: {now: timers.now.bind(timers)},
    Element,
    JSON,
    Object,
    Set,
    SpeechSynthesisUtterance: withDevice ? FakeUtterance : undefined,
    Care4OpenVoicePlayback: {
      create(_window, allowedText, onFailure) {
        assert.deepEqual([...allowedText], [core.AUDIBLE_DISCLOSURE, "Hello friend.", "Please sit."]);
        modelFailure = onFailure;
        return {
          synthesis: modelSynthesis,
          Utterance: FakeUtterance,
          activate() { modelActivations += 1; },
        };
      },
    },
    clearTimeout: timers.clearTimeout.bind(timers),
    document,
    setTimeout: timers.setTimeout.bind(timers),
    speechSynthesis: withDevice ? synthesis : undefined,
    window: null,
  });
  window.window = window;
  const context = vm.createContext(window);
  vm.runInContext(
    fs.readFileSync(
      path.join(__dirname, "../../static/js/synthetic-speech-core.js"),
      "utf8",
    ),
    context,
  );
  vm.runInContext(
    fs.readFileSync(
      path.join(__dirname, "../../static/js/local-synthetic-speech.js"),
      "utf8",
    ),
    context,
  );
  return {
    window, document, textOnly, synthesis, modelSynthesis, actionButtons, channels, engine, status,
    modelActivations: () => modelActivations, failModel: () => modelFailure(),
  };
}

test("browser controller wires DOM controls, disclosure, lifecycle, and revocation without autoplay", () => {
  const {window, document, textOnly, synthesis, actionButtons, channels} = browserSpeechPage();
  assert.equal(synthesis.spoken.length, 0, "controller must not autoplay");
  textOnly.checked = false;
  textOnly.emit("change");
  actionButtons.play.emit("click");
  assert.equal(synthesis.spoken[0].text, core.AUDIBLE_DISCLOSURE);
  assert.equal(channels[0].name, "care4-synthetic-speech-control");
  channels[0].emit("message", {data: "CANCEL_ACTIVE_PLAYBACK"});
  assert.ok(synthesis.cancelCount > 0);
  document.emit("submit");
  document.hidden = true;
  document.emit("visibilitychange");
  window.emit("error");
  window.emit("unhandledrejection");
  window.emit("pagehide");
  assert.equal(channels[0].closed, true);
});

test("the selected model works without operating-system voices and requires explicit Play", () => {
  const page = browserSpeechPage({withModel: true, withDevice: false});
  assert.equal(page.engine.value, "model");
  assert.equal(page.engine.options[1].disabled, true);
  assert.equal(page.modelActivations(), 0);
  page.textOnly.checked = false;
  page.textOnly.emit("change");
  assert.equal(page.modelActivations(), 0);
  page.actionButtons.play.emit("click");
  assert.equal(page.modelActivations(), 1);
  assert.equal(page.modelSynthesis.spoken[0].text, core.AUDIBLE_DISCLOSURE);
});

test("model failure offers an explicit local device fallback with a new disclosure", () => {
  const page = browserSpeechPage({withModel: true});
  page.textOnly.checked = false;
  page.textOnly.emit("change");
  page.actionButtons.play.emit("click");
  page.failModel();
  assert.equal(page.engine.options[0].disabled, true);
  assert.equal(page.synthesis.spoken.length, 0);
  assert.match(page.status.textContent, /Installed device voice/);
  page.engine.value = "device";
  page.engine.emit("change");
  assert.equal(page.textOnly.checked, true);
  page.textOnly.checked = false;
  page.textOnly.emit("change");
  page.actionButtons.play.emit("click");
  assert.equal(page.synthesis.spoken[0].text, core.AUDIBLE_DISCLOSURE);
  page.channels[0].emit("message", {data: "CANCEL_ACTIVE_PLAYBACK"});
  page.engine.value = "model";
  page.engine.emit("change");
  page.textOnly.checked = false;
  page.textOnly.emit("change");
  page.actionButtons.play.emit("click");
  assert.equal(page.modelActivations(), 1);
  assert.equal(page.engine.disabled, true);
});

test("unrecognized model roots do not activate the model", () => {
  const page = browserSpeechPage({withModel: true, modelRoot: "//example.invalid/local-voice/"});
  assert.equal(page.engine.options[0].disabled, true);
  assert.equal(page.engine.value, "device");
  assert.equal(page.modelActivations(), 0);
});

test("revocation broadcaster sends one bounded cancellation message and closes", () => {
  const channels = [];
  class FakeBroadcastChannel {
    constructor(name) {
      this.name = name;
      this.messages = [];
      this.closed = false;
      channels.push(this);
    }

    postMessage(message) {
      this.messages.push(message);
    }

    close() {
      this.closed = true;
    }
  }
  const window = {BroadcastChannel: FakeBroadcastChannel};
  vm.runInNewContext(
    fs.readFileSync(
      path.join(__dirname, "../../static/js/synthetic-speech-cancel.js"),
      "utf8",
    ),
    {window},
  );
  assert.equal(channels.length, 1);
  assert.equal(channels[0].name, "care4-synthetic-speech-control");
  assert.deepEqual(channels[0].messages, ["CANCEL_ACTIVE_PLAYBACK"]);
  assert.equal(channels[0].closed, true);
});
