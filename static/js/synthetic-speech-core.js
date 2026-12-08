"use strict";

/*
 * Pure, dependency-injected browser-local synthetic-speech state machine.
 *
 * This file intentionally has no network, media-capture, persistence, or DOM
 * dependency. It is loaded directly by browsers and exported through
 * module.exports only so Node's built-in test runner can exercise the same
 * implementation.
 */
((root, factory) => {
  const api = factory();
  if (typeof module === "object" && module !== null && module.exports) {
    module.exports = api;
  }
  root.Care4SyntheticSpeechCore = api;
})(typeof globalThis === "object" ? globalThis : this, () => {
  const AUDIBLE_DISCLOSURE =
    "This is a synthetic simulation. It is not the care recipient’s real voice and does not exactly reproduce how the person will speak or behave.";
  const MAX_SAFE_SEED = 9_007_199_254_740_991;
  const PLAN_KEYS = Object.freeze([
    "base_dialogue_digest",
    "catalog_version",
    "chunks",
    "communication_style_profile_version",
    "derivation_id",
    "deterministic_seed",
    "disclosure_required",
    "fallback_reason",
    "language",
    "policy_version",
    "rate",
    "rendered_dialogue_digest",
    "rendered_display_dialogue",
    "repetition",
    "response_latency_ms",
    "scenario_version",
    "schema_version",
    "selected_variant_id",
    "selected_variant_version",
    "volume",
  ]);
  const CHUNK_KEYS = Object.freeze(["pause_after_ms", "text"]);
  const REPETITION_KEYS = Object.freeze([
    "applied_repetitions",
    "frequency",
    "maximum_repetitions",
    "repeated_text",
  ]);
  const ACTIVE_STATES = new Set([
    "waiting",
    "speaking",
    "paused-waiting",
    "paused-speaking",
  ]);
  const SEMANTIC_VERSION_PATTERN = /^[1-9][0-9]*\.[0-9]+(?:\.[0-9]+)?$/u;
  const LANGUAGE_PATTERN =
    /^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|[0-9]{3}))?(?:-(?:[A-Za-z0-9]{5,8}|[0-9][A-Za-z0-9]{3}))*(?:-[xX](?:-[A-Za-z0-9]{1,8})+)?$/u;
  const SHA256_PATTERN = /^[a-f0-9]{64}$/u;
  const SAFE_CODE_PATTERN = /^[A-Z][A-Z0-9_]{1,63}$/u;
  const VARIANT_ID_PATTERN = /^(?=.{1,80}$)[a-z0-9]+(?:_[a-z0-9]+)*$/u;
  const REPETITION_FREQUENCIES = new Set(["NONE", "OCCASIONAL", "FREQUENT"]);
  const FORBIDDEN_CONTROL_PATTERN = /[\u0000-\u001f\u007f-\u009f]/u;
  const LONE_SURROGATE_PATTERN =
    /[\ud800-\udbff](?![\udc00-\udfff])|(^|[^\ud800-\udbff])[\udc00-\udfff]/u;
  const ENTITY_PATTERN =
    /&(?:#[0-9]{1,8}|#[xX][0-9A-Fa-f]{1,8}|[A-Za-z][A-Za-z0-9]{1,31});/u;

  function isPlainObject(value) {
    return (
      value !== null &&
      typeof value === "object" &&
      !Array.isArray(value) &&
      Object.getPrototypeOf(value) === Object.prototype
    );
  }

  function hasExactKeys(value, expectedKeys) {
    if (!isPlainObject(value)) return false;
    const actual = Object.keys(value).sort();
    const expected = [...expectedKeys].sort();
    return (
      actual.length === expected.length &&
      actual.every((key, index) => key === expected[index])
    );
  }

  function isPlainSpeechText(value, maximum) {
    return (
      typeof value === "string" &&
      value.length > 0 &&
      value.length <= maximum &&
      !FORBIDDEN_CONTROL_PATTERN.test(value) &&
      !LONE_SURROGATE_PATTERN.test(value) &&
      !value.includes("<") &&
      !value.includes(">") &&
      !ENTITY_PATTERN.test(value)
    );
  }

  function isVersion(value) {
    return (
      typeof value === "string" &&
      value.length <= 32 &&
      SEMANTIC_VERSION_PATTERN.test(value)
    );
  }

  function isSafeSystemVoiceName(value) {
    return typeof value === "string" && isPlainSpeechText(value, 256);
  }

  function canonicalizeLanguageTag(value) {
    if (
      typeof value !== "string" ||
      value.length === 0 ||
      value.length > 64 ||
      !LANGUAGE_PATTERN.test(value)
    ) {
      return null;
    }
    const parts = value.split("-");
    const canonical = [parts[0].toLowerCase()];
    let index = 1;
    if (
      index < parts.length &&
      parts[index].length === 4 &&
      /^[A-Za-z]{4}$/u.test(parts[index])
    ) {
      canonical.push(
        `${parts[index][0].toUpperCase()}${parts[index].slice(1).toLowerCase()}`,
      );
      index += 1;
    }
    if (
      index < parts.length &&
      (/^[A-Za-z]{2}$/u.test(parts[index]) || /^[0-9]{3}$/u.test(parts[index]))
    ) {
      canonical.push(
        /^[A-Za-z]{2}$/u.test(parts[index])
          ? parts[index].toUpperCase()
          : parts[index],
      );
      index += 1;
    }
    for (; index < parts.length; index += 1) {
      canonical.push(parts[index].toLowerCase());
    }
    return canonical.join("-");
  }

  function normalizeVoiceName(value) {
    if (!isSafeSystemVoiceName(value)) return null;
    let normalized;
    try {
      normalized = value.normalize("NFC");
    } catch (_error) {
      return null;
    }
    return isSafeSystemVoiceName(normalized) ? normalized : null;
  }

  function boundedPlaybackRate(value, fallback) {
    const numeric = Number(value);
    return Number.isFinite(numeric) && numeric >= 0.75 && numeric <= 1.25
      ? numeric
      : fallback;
  }

  function hasBoundedRepetitionMetadata(value) {
    if (
      !hasExactKeys(value, REPETITION_KEYS) ||
      !REPETITION_FREQUENCIES.has(value.frequency) ||
      !Number.isSafeInteger(value.maximum_repetitions) ||
      value.maximum_repetitions < 0 ||
      value.maximum_repetitions > 3 ||
      !Number.isSafeInteger(value.applied_repetitions) ||
      value.applied_repetitions < 0 ||
      value.applied_repetitions > value.maximum_repetitions
    ) {
      return false;
    }
    return (
      value.repeated_text === null ||
      isPlainSpeechText(value.repeated_text, 200)
    );
  }

  function hasValidVariantMetadata(value) {
    const hasVariant =
      typeof value.selected_variant_id === "string" &&
      VARIANT_ID_PATTERN.test(value.selected_variant_id) &&
      isVersion(value.selected_variant_version);
    const hasFallback =
      value.selected_variant_id === null &&
      value.selected_variant_version === null &&
      typeof value.fallback_reason === "string" &&
      SAFE_CODE_PATTERN.test(value.fallback_reason);
    return (
      (hasVariant && value.fallback_reason === null) ||
      hasFallback
    );
  }

  function validatePlan(value) {
    if (!hasExactKeys(value, PLAN_KEYS)) return null;
    if (
      value.schema_version !== "2.0" ||
      !Number.isSafeInteger(value.communication_style_profile_version) ||
      value.communication_style_profile_version < 1 ||
      value.communication_style_profile_version > 2_147_483_647 ||
      !isVersion(value.scenario_version) ||
      !isVersion(value.policy_version) ||
      !isVersion(value.catalog_version) ||
      typeof value.derivation_id !== "string" ||
      !SHA256_PATTERN.test(value.derivation_id) ||
      typeof value.base_dialogue_digest !== "string" ||
      !SHA256_PATTERN.test(value.base_dialogue_digest) ||
      typeof value.rendered_dialogue_digest !== "string" ||
      !SHA256_PATTERN.test(value.rendered_dialogue_digest) ||
      !Number.isSafeInteger(value.deterministic_seed) ||
      value.deterministic_seed < 0 ||
      value.deterministic_seed > MAX_SAFE_SEED ||
      value.disclosure_required !== true ||
      !hasValidVariantMetadata(value) ||
      !isPlainSpeechText(value.rendered_display_dialogue, 4000) ||
      canonicalizeLanguageTag(value.language) === null ||
      typeof value.rate !== "number" ||
      !Number.isFinite(value.rate) ||
      value.rate < 0.75 ||
      value.rate > 1.25 ||
      typeof value.volume !== "number" ||
      !Number.isFinite(value.volume) ||
      value.volume < 0.5 ||
      value.volume > 1 ||
      !Number.isSafeInteger(value.response_latency_ms) ||
      value.response_latency_ms < 0 ||
      value.response_latency_ms > 10_000 ||
      !hasBoundedRepetitionMetadata(value.repetition) ||
      !Array.isArray(value.chunks) ||
      value.chunks.length < 1 ||
      value.chunks.length > 32
    ) {
      return null;
    }
    let totalLength = 0;
    let totalPause = value.response_latency_ms;
    for (const chunk of value.chunks) {
      if (
        !hasExactKeys(chunk, CHUNK_KEYS) ||
        !isPlainSpeechText(chunk.text, 500) ||
        !Number.isSafeInteger(chunk.pause_after_ms) ||
        chunk.pause_after_ms < 0 ||
        chunk.pause_after_ms > 3000
      ) {
        return null;
      }
      totalLength += chunk.text.length;
      totalPause += chunk.pause_after_ms;
    }
    if (totalLength > 4000 || totalPause > 20_000) return null;
    if (
      value.chunks.map((chunk) => chunk.text).join(" ") !==
      value.rendered_display_dialogue
    ) {
      return null;
    }
    return Object.freeze(value);
  }

  function selectLocalVoiceResult(voices, language) {
    const requestedLanguage = canonicalizeLanguageTag(language);
    if (
      requestedLanguage === null ||
      !Array.isArray(voices) ||
      voices.length > 256
    ) {
      return Object.freeze({
        key: null,
        reason: "INVALID_LOCAL_VOICE_INVENTORY",
        voice: null,
      });
    }
    const groups = new Map();
    const seenReferences = new Set();
    for (const voice of voices) {
      if (
        voice === null ||
        (typeof voice !== "object" && typeof voice !== "function") ||
        seenReferences.has(voice)
      ) {
        continue;
      }
      seenReferences.add(voice);
      let localService;
      let language;
      let name;
      try {
        localService = voice.localService;
        language = voice.lang;
        name = voice.name;
      } catch (_error) {
        continue;
      }
      // The getter-safe local variable enforces: voice.localService === true.
      if (!(localService === true)) continue;
      const canonicalLanguage = canonicalizeLanguageTag(language);
      const normalizedName = normalizeVoiceName(name);
      if (canonicalLanguage === null || normalizedName === null) continue;
      const key = `${canonicalLanguage}\u0000${normalizedName}`;
      const group = groups.get(key) || {
        key,
        language: canonicalLanguage,
        voices: [],
      };
      group.voices.push(voice);
      groups.set(key, group);
    }
    const requestedPrimary = requestedLanguage.split("-", 1)[0];
    const sortedGroups = [...groups.values()].sort((left, right) =>
      left.key < right.key ? -1 : left.key > right.key ? 1 : 0,
    );
    const exactGroups = sortedGroups.filter(
      (group) => group.language === requestedLanguage,
    );
    const primaryGroups = sortedGroups.filter(
      (group) =>
        group.language.split("-", 1)[0] === requestedPrimary &&
        group.language !== requestedLanguage,
    );
    const selected = exactGroups[0] || primaryGroups[0] || null;
    if (!selected) {
      return Object.freeze({
        key: null,
        reason: "NO_COMPATIBLE_LOCAL_VOICE",
        voice: null,
      });
    }
    if (selected.voices.length !== 1) {
      return Object.freeze({
        key: selected.key,
        reason: "AMBIGUOUS_LOCAL_VOICE",
        voice: null,
      });
    }
    return Object.freeze({
      key: selected.key,
      reason: null,
      voice: selected.voices[0],
    });
  }

  function selectLocalVoice(voices, language) {
    return selectLocalVoiceResult(voices, language).voice;
  }

  function localVoiceSelectionKey(voice) {
    if (!voice) {
      return null;
    }
    let localService;
    let language;
    let name;
    try {
      localService = voice.localService;
      language = voice.lang;
      name = voice.name;
    } catch (_error) {
      return null;
    }
    if (
      localService !== true ||
      typeof language !== "string" ||
      typeof name !== "string"
    ) {
      return null;
    }
    const canonicalLanguage = canonicalizeLanguageTag(language);
    const normalizedName = normalizeVoiceName(name);
    if (canonicalLanguage === null || normalizedName === null) return null;
    return `${canonicalLanguage}\u0000${normalizedName}`;
  }

  function createSyntheticSpeechController(options) {
    const plan = validatePlan(options.plan);
    const canonicalLanguage = canonicalizeLanguageTag(plan?.language);
    const visibleText = options.visibleText;
    const synthesis = options.synthesis;
    const Utterance = options.Utterance;
    const timers = options.timers;
    const setStatus =
      typeof options.setStatus === "function" ? options.setStatus : () => {};
    const onState =
      typeof options.onState === "function" ? options.onState : () => {};
    if (
      !plan ||
      canonicalLanguage === null ||
      visibleText !== plan?.rendered_display_dialogue ||
      !synthesis ||
      typeof Utterance !== "function" ||
      !timers ||
      typeof timers.setTimeout !== "function" ||
      typeof timers.clearTimeout !== "function" ||
      typeof timers.now !== "function" ||
      ["cancel", "getVoices", "pause", "resume", "speak"].some(
        (method) => typeof synthesis[method] !== "function",
      )
    ) {
      return null;
    }

    let selectedVoice = null;
    let voiceSelectionReason = "NO_COMPATIBLE_LOCAL_VOICE";
    let state = "idle";
    let timerId = null;
    let waitDeadline = 0;
    let remainingDelay = 0;
    let nextChunkIndex = 0;
    let activeUtterance = null;
    let playbackToken = 0;
    let hasPlayed = false;
    let disclosureSpoken = false;
    let textOnly = true;
    let muted = false;
    let playbackRate = plan.rate;
    let destroyed = false;
    let revoked = false;

    const snapshot = () =>
      Object.freeze({
        disclosureSpoken,
        hasPlayed,
        muted,
        playbackRate,
        revoked,
        selectedVoiceAvailable: selectedVoice !== null,
        state,
        textOnly,
        voiceUnavailableReason: voiceSelectionReason,
      });
    const emitState = () => onState(snapshot());
    const playbackIsActive = () => ACTIVE_STATES.has(state);
    const speechIsEnabled = () =>
      !destroyed && !revoked && selectedVoice !== null && !textOnly && !muted;

    const clearTimer = () => {
      if (timerId !== null) timers.clearTimeout(timerId);
      timerId = null;
      waitDeadline = 0;
    };

    const cancelPlayback = (message, nextState = "stopped") => {
      playbackToken += 1;
      clearTimer();
      activeUtterance = null;
      nextChunkIndex = 0;
      remainingDelay = 0;
      state = nextState;
      try {
        synthesis.cancel();
      } catch (_error) {
        state = "error";
        selectedVoice = null;
      }
      emitState();
      if (message) setStatus(message);
    };

    const failClosed = (message) => {
      textOnly = true;
      selectedVoice = null;
      cancelPlayback(message, "error");
    };

    const currentInventoryVoice = () => {
      let voices;
      try {
        voices = synthesis.getVoices();
      } catch (_error) {
        return null;
      }
      const result = selectLocalVoiceResult(voices, canonicalLanguage);
      voiceSelectionReason = result.reason;
      return result.key === localVoiceSelectionKey(selectedVoice)
        ? result.voice
        : null;
    };

    const unavailableVoiceMessage = () =>
      voiceSelectionReason === "AMBIGUOUS_LOCAL_VOICE"
        ? "Synthetic speech stopped because the browser reports an ambiguous local voice (AMBIGUOUS_LOCAL_VOICE). Continue with text."
        : "Synthetic speech stopped because a matching local voice is no longer available.";

    const finishPlayback = () => {
      activeUtterance = null;
      options.releasePlayback?.();
      state = "completed";
      nextChunkIndex = 0;
      remainingDelay = 0;
      emitState();
      setStatus(
        "Synthetic speech finished. The visible text remains authoritative.",
      );
    };

    let speakNext;
    const scheduleNext = (delay, token) => {
      remainingDelay = delay;
      waitDeadline = timers.now() + delay;
      state = "waiting";
      emitState();
      timerId = timers.setTimeout(() => {
        timerId = null;
        waitDeadline = 0;
        if (token === playbackToken) speakNext(token);
      }, delay);
    };

    const createUtterance = (text) => {
      if (!isPlainSpeechText(text, 4000)) return null;
      const inventoryVoice = currentInventoryVoice();
      if (!inventoryVoice || inventoryVoice.localService !== true) return null;
      const utterance = new Utterance(text);
      utterance.voice = inventoryVoice;
      utterance.lang = canonicalLanguage;
      utterance.rate = playbackRate;
      utterance.volume = plan.volume;
      utterance.pitch = 1;
      return utterance;
    };

    const speakDisclosure = (token) => {
      if (token !== playbackToken || !speechIsEnabled()) {
        cancelPlayback(
          "Synthetic speech stopped. Continue with the authoritative visible text.",
        );
        return;
      }
      let utterance;
      try {
        utterance = createUtterance(AUDIBLE_DISCLOSURE);
      } catch (_error) {
        utterance = null;
      }
      if (!utterance) {
        failClosed(
          unavailableVoiceMessage(),
        );
        return;
      }
      activeUtterance = utterance;
      state = "speaking";
      emitState();
      setStatus("Playing the required synthetic-speech disclosure.");
      utterance.addEventListener(
        "end",
        () => {
          if (token !== playbackToken || activeUtterance !== utterance) return;
          activeUtterance = null;
          disclosureSpoken = true;
          scheduleNext(plan.response_latency_ms, token);
        },
        {once: true},
      );
      utterance.addEventListener(
        "error",
        () => {
          if (token === playbackToken) {
            failClosed(
              "Synthetic speech stopped during its disclosure. Continue with text.",
            );
          }
        },
        {once: true},
      );
      try {
        synthesis.speak(utterance);
      } catch (_error) {
        failClosed(
          "Synthetic speech disclosure could not start. Continue with text.",
        );
      }
    };

    speakNext = (token) => {
      if (token !== playbackToken || !speechIsEnabled()) {
        cancelPlayback(
          "Synthetic speech stopped. Continue with the authoritative visible text.",
        );
        return;
      }
      if (nextChunkIndex >= plan.chunks.length) {
        finishPlayback();
        return;
      }
      const chunkIndex = nextChunkIndex;
      const chunk = plan.chunks[chunkIndex];
      let utterance;
      try {
        utterance = createUtterance(chunk.text);
      } catch (_error) {
        utterance = null;
      }
      if (!utterance) {
        failClosed(
          unavailableVoiceMessage(),
        );
        return;
      }
      activeUtterance = utterance;
      state = "speaking";
      emitState();
      setStatus(
        `Playing synthetic speech segment ${chunkIndex + 1} of ${plan.chunks.length}.`,
      );
      utterance.addEventListener(
        "end",
        () => {
          if (token !== playbackToken || activeUtterance !== utterance) return;
          activeUtterance = null;
          nextChunkIndex += 1;
          if (nextChunkIndex >= plan.chunks.length) {
            finishPlayback();
          } else {
            scheduleNext(chunk.pause_after_ms, token);
          }
        },
        {once: true},
      );
      utterance.addEventListener(
        "error",
        () => {
          if (token === playbackToken) {
            failClosed(
              "Synthetic speech stopped after a browser playback error. Continue with text.",
            );
          }
        },
        {once: true},
      );
      try {
        synthesis.speak(utterance);
      } catch (_error) {
        failClosed("Synthetic speech could not start. Continue with text.");
      }
    };

    const refreshVoices = () => {
      if (destroyed || revoked) return false;
      let voices;
      try {
        voices = synthesis.getVoices();
      } catch (_error) {
        failClosed(
          "Optional speech is unavailable after a browser voice error. Continue with text.",
        );
        return false;
      }
      const hadPriorVoice = selectedVoice !== null;
      const priorKey = localVoiceSelectionKey(selectedVoice);
      const selection = selectLocalVoiceResult(voices, canonicalLanguage);
      const nextVoice = selection.voice;
      const nextKey = selection.key;
      voiceSelectionReason = selection.reason;
      if (
        nextVoice === null &&
        selection.reason === "AMBIGUOUS_LOCAL_VOICE"
      ) {
        textOnly = true;
        selectedVoice = null;
        cancelPlayback(
          playbackIsActive()
            ? "Synthetic speech stopped because the browser reports an ambiguous local voice (AMBIGUOUS_LOCAL_VOICE). Continue with text."
            : "Optional speech returned to text-only because the browser reports an ambiguous local voice (AMBIGUOUS_LOCAL_VOICE).",
          playbackIsActive() ? "error" : "stopped",
        );
        return false;
      }
      const priorVoiceBecameUnavailable =
        hadPriorVoice &&
        (priorKey === null || nextVoice === null || nextKey !== priorKey);
      if (playbackIsActive() && priorVoiceBecameUnavailable) {
        textOnly = true;
        failClosed(
          selection.reason === "AMBIGUOUS_LOCAL_VOICE"
            ? "Synthetic speech stopped because the browser reports an ambiguous local voice (AMBIGUOUS_LOCAL_VOICE). Continue with text."
            : "Synthetic speech stopped because the browser no longer reports a matching local voice. Continue with text.",
        );
        return false;
      }
      if (priorVoiceBecameUnavailable) {
        textOnly = true;
        selectedVoice = null;
        cancelPlayback(
          selection.reason === "AMBIGUOUS_LOCAL_VOICE"
            ? "Optional speech returned to text-only because the browser reports an ambiguous local voice (AMBIGUOUS_LOCAL_VOICE)."
            : "Optional speech returned to text-only because the selected local voice is no longer available.",
        );
        return false;
      }
      selectedVoice = nextVoice;
      emitState();
      if (textOnly) {
        setStatus("Text-only mode is active. No synthetic speech has started.");
      } else if (!selectedVoice) {
        setStatus(
          selection.reason === "AMBIGUOUS_LOCAL_VOICE"
            ? "Optional speech is unavailable because the browser reports an ambiguous local voice (AMBIGUOUS_LOCAL_VOICE). Continue with text."
            : "Optional speech is unavailable because no matching installed local voice is reported.",
        );
      } else if (!muted && !playbackIsActive()) {
        setStatus(
          "Local synthetic speech is ready. It starts only when Play is selected.",
        );
      }
      return selectedVoice !== null;
    };

    const beginPlayback = () => {
      if (!speechIsEnabled() || !refreshVoices()) return false;
      cancelPlayback(null, "idle");
      try {
        options.activatePlayback?.();
      } catch (_error) {
        failClosed("Local speech could not start. Continue with the visible text.");
        return false;
      }
      hasPlayed = true;
      nextChunkIndex = 0;
      const token = playbackToken;
      if (plan.disclosure_required && !disclosureSpoken) {
        speakDisclosure(token);
      } else {
        scheduleNext(plan.response_latency_ms, token);
      }
      return true;
    };

    const pause = () => {
      if (state === "waiting") {
        remainingDelay = Math.max(0, waitDeadline - timers.now());
        clearTimer();
        state = "paused-waiting";
      } else if (state === "speaking") {
        try {
          synthesis.pause();
        } catch (_error) {
          failClosed("Synthetic speech stopped after a browser playback error.");
          return false;
        }
        state = "paused-speaking";
      } else {
        return false;
      }
      emitState();
      setStatus("Synthetic speech paused. No simulation timer is running.");
      return true;
    };

    const resume = () => {
      if (!speechIsEnabled()) return false;
      if (state === "paused-waiting") {
        scheduleNext(remainingDelay, playbackToken);
      } else if (state === "paused-speaking") {
        try {
          synthesis.resume();
        } catch (_error) {
          failClosed("Synthetic speech stopped after a browser playback error.");
          return false;
        }
        state = "speaking";
        emitState();
      } else {
        return false;
      }
      setStatus("Synthetic speech resumed.");
      return true;
    };

    const setTextOnly = (enabled) => {
      if (destroyed || revoked) return;
      textOnly = enabled === true;
      if (textOnly) {
        cancelPlayback("Text-only mode is active. Synthetic speech is stopped.");
      } else {
        refreshVoices();
      }
      emitState();
    };

    const setMuted = (enabled) => {
      muted = enabled === true;
      if (muted) {
        cancelPlayback("Synthetic speech is muted and stopped.");
      } else {
        refreshVoices();
      }
      emitState();
    };

    const setRate = (value) => {
      const nextRate = boundedPlaybackRate(value, plan.rate);
      playbackRate = nextRate;
      if (playbackIsActive()) {
        cancelPlayback(
          "Playback rate changed. Select Play to start from the beginning.",
        );
      }
      emitState();
      return nextRate;
    };

    const lifecycleCancel = (message) => {
      cancelPlayback(
        message ||
          "Synthetic speech stopped before leaving or changing this simulation.",
      );
    };

    const fatalError = () => {
      if (playbackIsActive()) {
        failClosed(
          "Synthetic speech stopped after a browser error. Continue with text.",
        );
      }
    };

    const voiceListener = () => refreshVoices();
    if (typeof synthesis.addEventListener === "function") {
      synthesis.addEventListener("voiceschanged", voiceListener);
    } else if ("onvoiceschanged" in synthesis) {
      synthesis.onvoiceschanged = voiceListener;
    }
    refreshVoices();

    return Object.freeze({
      destroy() {
        destroyed = true;
        lifecycleCancel();
        if (typeof synthesis.removeEventListener === "function") {
          synthesis.removeEventListener("voiceschanged", voiceListener);
        } else if (synthesis.onvoiceschanged === voiceListener) {
          synthesis.onvoiceschanged = null;
        }
      },
      fatalError,
      getSnapshot: snapshot,
      lifecycleCancel,
      mute: setMuted,
      pause,
      play: beginPlayback,
      refreshVoices,
      replay: beginPlayback,
      resume,
      revoke() {
        revoked = true;
        textOnly = true;
        selectedVoice = null;
        lifecycleCancel(
          "Speech permission changed. Reload this page to check current access.",
        );
      },
      setRate,
      stop() {
        lifecycleCancel(
          "Synthetic speech stopped. The complete dialogue remains visible.",
        );
      },
      textOnly: setTextOnly,
    });
  }

  return Object.freeze({
    AUDIBLE_DISCLOSURE,
    MAX_SAFE_SEED,
    PLAN_KEYS,
    boundedPlaybackRate,
    canonicalizeLanguageTag,
    createSyntheticSpeechController,
    isPlainSpeechText,
    selectLocalVoice,
    selectLocalVoiceResult,
    validatePlan,
  });
});
