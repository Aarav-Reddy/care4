"use strict";

(() => {
  const core = window.Care4SyntheticSpeechCore;
  const root = document.querySelector("[data-synthetic-speech-controller]");
  if (!core || !root) return;

  const status = root.querySelector("[data-synthetic-speech-status]");
  const display = document.querySelector("[data-synthetic-speech-display]");
  const textOnly = root.querySelector(
    '[data-synthetic-speech-control="text-only"]',
  );
  const mute = root.querySelector('[data-synthetic-speech-control="mute"]');
  const rate = root.querySelector('[data-synthetic-speech-control="rate"]');
  const rateOutput = root.querySelector("[data-synthetic-speech-rate-output]");
  const engine = root.querySelector("[data-synthetic-speech-engine]");
  const buttons = Object.fromEntries(
    Array.from(root.querySelectorAll("[data-synthetic-speech-action]")).map(
      (button) => [
        button.getAttribute("data-synthetic-speech-action"),
        button,
      ],
    ),
  );
  const requiredButtons = ["play", "pause", "resume", "stop", "replay"];
  if (
    !status ||
    !display ||
    !textOnly ||
    !mute ||
    !rate ||
    !rateOutput ||
    requiredButtons.some((name) => !buttons[name])
  ) {
    return;
  }

  const setStatus = (message) => {
    status.textContent = message;
  };
  const disableAll = (message) => {
    textOnly.checked = true;
    textOnly.disabled = true;
    mute.disabled = true;
    if (engine) engine.disabled = true;
    rate.disabled = true;
    for (const button of Object.values(buttons)) button.disabled = true;
    setStatus(message);
  };
  const planId = root.getAttribute("data-synthetic-speech-plan-id");
  const planElement = planId ? document.getElementById(planId) : null;
  let plan = null;
  if (
    planElement &&
    planElement.getAttribute("type") === "application/json"
  ) {
    try {
      plan = JSON.parse(planElement.textContent || "");
    } catch (_error) {
      plan = null;
    }
  }

  if (!core.validatePlan(plan) || display.textContent !== plan.rendered_display_dialogue) {
    disableAll("This turn has no current speech plan. Continue with the visible text.");
    return;
  }

  const device = window.speechSynthesis && typeof window.SpeechSynthesisUtterance === "function"
    ? {synthesis: window.speechSynthesis, Utterance: window.SpeechSynthesisUtterance}
    : null;
  let model = null;
  let revoked = false;
  if (engine && root.getAttribute("data-open-voice-root") === "/local-voice/" &&
      core.canonicalizeLanguageTag(plan.language).split("-")[0] === "en") {
    const allowedText = new Set([core.AUDIBLE_DISCLOSURE, ...plan.chunks.map((chunk) => chunk.text)]);
    model = window.Care4OpenVoicePlayback?.create(window, allowedText, () => {
      if (revoked) return;
      controller?.textOnly(true);
      engine.options[0].disabled = true;
      textOnly.disabled = true;
      mute.disabled = true;
      engine.disabled = !device;
      setStatus(device
        ? "The local model could not play this turn. Select Installed device voice to try another local voice."
        : "The local model could not play this turn. Continue with the visible text.");
    }, setStatus, root.getAttribute("data-presentation-style"), plan.derivation_id);
  }
  if (engine) {
    engine.options[0].disabled = !model;
    engine.options[1].disabled = !device;
    engine.value = model ? "model" : "device";
    engine.disabled = !model || !device;
  }

  let controller;
  function selectEngine() {
    if (revoked) return;
    controller?.destroy();
    const output = engine?.value === "model" ? model : device;
    controller = output && core.createSyntheticSpeechController({
      plan,
      visibleText: display.textContent || "",
      synthesis: output.synthesis,
      Utterance: output.Utterance,
      activatePlayback: output.activate,
      releasePlayback: output.release,
      timers: {
        clearTimeout: (identifier) => window.clearTimeout(identifier),
        now: () => Date.now(),
        setTimeout: (callback, delay) => window.setTimeout(callback, delay),
      },
      setStatus,
      onState: (snapshot) => {
        if (snapshot.revoked) {
          disableAll("Speech permission changed. Reload this page to check current access.");
          return;
        }
        const enabled =
          snapshot.selectedVoiceAvailable &&
          !snapshot.textOnly &&
          !snapshot.muted;
        const active = new Set([
          "waiting",
          "speaking",
          "paused-waiting",
          "paused-speaking",
        ]).has(snapshot.state);
        buttons.play.disabled = !enabled || active;
        buttons.pause.disabled =
          !enabled ||
          (snapshot.state !== "waiting" && snapshot.state !== "speaking");
        buttons.resume.disabled =
          !enabled ||
          (snapshot.state !== "paused-waiting" &&
            snapshot.state !== "paused-speaking");
        buttons.stop.disabled = !active;
        buttons.replay.disabled =
          !enabled || active || !snapshot.hasPlayed;
        rate.disabled = !enabled || active;
        textOnly.checked = snapshot.textOnly;
        mute.checked = snapshot.muted;
        rate.value = String(snapshot.playbackRate);
        rateOutput.textContent = `${snapshot.playbackRate.toFixed(2)}×`;
      },
    });
    if (controller) {
      textOnly.disabled = false;
      mute.disabled = false;
    }
  }
  selectEngine();
  if (!controller) {
    disableAll(
      "Optional speech is unavailable in this browser. Continue with the visible text.",
    );
    return;
  }

  if (engine) engine.addEventListener("change", selectEngine);
  function startSpeech(action) {
    if (document.querySelector("[data-candidate-dictation]")) {
      document.dispatchEvent(new Event("care4-speech-start"));
    }
    return controller[action]();
  }
  buttons.play.addEventListener("click", () => startSpeech("play"));
  buttons.replay.addEventListener("click", () => startSpeech("replay"));
  buttons.pause.addEventListener("click", () => controller.pause());
  buttons.resume.addEventListener("click", () => controller.resume());
  buttons.stop.addEventListener("click", () => controller.stop());
  textOnly.addEventListener("change", () =>
    controller.textOnly(textOnly.checked),
  );
  mute.addEventListener("change", () => controller.mute(mute.checked));
  rate.addEventListener("input", () => controller.setRate(rate.value));

  const cancelForTransition = () =>
    controller.lifecycleCancel(
      "Synthetic speech stopped before leaving or changing this simulation.",
    );
  let controlChannel = null;
  if (typeof window.BroadcastChannel === "function") {
    try {
      controlChannel = new window.BroadcastChannel(
        "care4-synthetic-speech-control",
      );
      controlChannel.addEventListener("message", (event) => {
        if (event.data === "CANCEL_ACTIVE_PLAYBACK") {
          revoked = true;
          controller.revoke();
        }
      });
      controlChannel.addEventListener("messageerror", () =>
        controller.lifecycleCancel(
          "Synthetic speech stopped after a browser control-channel error.",
        ),
      );
    } catch (_error) {
      controlChannel = null;
    }
  }
  const closeControlChannel = () => {
    if (controlChannel !== null) {
      try {
        controlChannel.close();
      } catch (_error) {
        // The speech controller remains locally cancelled.
      }
      controlChannel = null;
    }
  };
  const destroy = () => {
    controller.destroy();
    closeControlChannel();
  };

  document.addEventListener("submit", cancelForTransition, true);
  document.addEventListener("care4-dictation-start", () =>
    controller.lifecycleCancel("Synthetic speech stopped before microphone use."),
  );
  document.addEventListener(
    "click",
    (event) => {
      if (event.target instanceof Element && event.target.closest("a[href]")) {
        cancelForTransition();
      }
    },
    true,
  );
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      controller.lifecycleCancel(
        "Synthetic speech stopped because the simulation page is no longer visible.",
      );
    }
  });
  window.addEventListener("pagehide", destroy);
  window.addEventListener("beforeunload", destroy);
  window.addEventListener("popstate", cancelForTransition);
  window.addEventListener("hashchange", cancelForTransition);
  window.addEventListener("error", () => controller.fatalError());
  window.addEventListener("unhandledrejection", () =>
    controller.fatalError(),
  );
})();
