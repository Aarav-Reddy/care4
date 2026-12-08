"use strict";

((root, factory) => {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root.document) api.install(root, root.document);
})(typeof window === "object" ? window : globalThis, () => {
  const examples = new Map([
    ["ACKNOWLEDGE_CONCERN", ["I understand", "I hear you", "I understand your concern", "That is important to you"]],
    ["ASK_CLARIFYING_QUESTION", ["Can you tell me more", "What would you like to finish", "What would you like to finish first", "What do you mean"]],
    ["ALLOW_RESPONSE_TIME", ["Take your time"]],
    ["FOLLOW_AUTHORIZED_PLAN", ["Follow the plan", "Let's follow the care plan", "Follow the approved plan"]],
    ["PAUSE", ["Let's pause", "Let's take a break", "We can stop here"]],
    ["ESCALATE_PER_POLICY", ["Contact the supervisor", "I will ask my supervisor", "Follow the escalation policy"]],
    ["ARGUE_OR_REPEAT_CORRECTION", ["Repeat the correction", "Argue about the correction"]],
  ]);

  function normalize(text) {
    return text.normalize("NFKC").toLowerCase().replace(/[.,!?]/gu, "").replace(/\s+/gu, " ").trim();
  }

  function matchAction(text, options) {
    const phrase = normalize(text);
    if (!phrase) return null;
    const matches = options.filter(({code, label}) =>
      [label, ...(examples.get(code) || [])].some((example) => normalize(example) === phrase));
    return matches.length === 1 ? matches[0] : null;
  }

  function install(win, doc) {
    const panel = doc.querySelector("[data-candidate-dictation]");
    if (!panel) return;
    const field = (name) => panel.querySelector("[data-dictation-" + name + "]");
    const consent = field("consent"), start = field("start"), stop = field("stop");
    const discard = field("discard"), review = field("review"), words = field("text");
    const suggestion = field("suggestion"), use = field("use"), status = field("status");
    const form = panel.closest(".response-composer").querySelector("form");
    const question = form.querySelector('select[name="question_code"]');
    let voiceQuestion = "";
    const actions = Array.from(form.querySelectorAll('input[name="action_codes"]'), (radio) => ({
      radio, code: radio.value, label: radio.closest("label").querySelector("strong").textContent.trim(),
    }));
    const shownExamples = actions.filter(({code}) => examples.has(code))
      .map(({code, label}) => "“" + examples.get(code)[0] + "” for " + label);
    field("examples").textContent = "Say a listed action." +
      (shownExamples.length ? " You can also say " + shownExamples.join(", or ") + "." : "");
    const Context = win.AudioContext || win.webkitAudioContext;
    let job = null, stage = "off", revoked = false;
    const supported = win.isSecureContext && !!win.navigator.mediaDevices?.getUserMedia &&
      !!Context && !!win.AudioWorkletNode && !!win.Worker;
    const valid = (current) => job === current && !revoked && consent.checked && !doc.hidden;

    function update(message) {
      start.disabled = !supported || revoked || !consent.checked || stage !== "off";
      stop.disabled = stage !== "listening";
      discard.disabled = stage === "off";
      review.hidden = stage !== "review";
      use.disabled = stage !== "review" || !matchAction(words.value, actions);
      status.textContent = message;
    }
    function stopTracks(stream) {
      for (const track of stream?.getTracks() || []) track.stop();
    }
    function releaseMicrophone(current) {
      stopTracks(current.stream);
      current.stream = null;
      if (current.node) {
        current.node.port.onmessage = null;
        current.node.port.close();
        current.node.disconnect();
        current.node = null;
      }
      current.source?.disconnect();
      current.source = null;
      current.context?.close().catch(() => {});
      current.context = null;
    }
    function cancel(message) {
      const old = job;
      job = null;
      if (old) {
        win.clearTimeout(old.timer);
        old.request.abort();
        old.worker?.terminate();
        releaseMicrophone(old);
      }
      words.value = "";
      suggestion.textContent = "";
      stage = "off";
      update(message);
    }
    function match() {
      const result = matchAction(words.value, actions);
      suggestion.textContent = result ? "You can select “" + result.label + "”." :
        "No exact match. Edit the words or choose a listed action below.";
      use.disabled = !result;
    }
    function timed(current, callback, milliseconds) {
      win.clearTimeout(current.timer);
      current.timer = win.setTimeout(() => { if (valid(current)) callback(); }, milliseconds);
    }
    function transcribe(current, samples) {
      if (!valid(current) || !["listening", "finishing"].includes(stage)) return;
      releaseMicrophone(current);
      if (!(samples instanceof Float32Array) || samples.length < 4000 ||
          samples.length > 192000 || !samples.every(Number.isFinite)) {
        cancel("Microphone off. Record a short phrase or choose an action below.");
        return;
      }
      if (!samples.some(sample => sample !== 0)) {
        cancel("The microphone captured silence. Check the input device or choose an action below.");
        return;
      }
      stage = "transcribing";
      update("Microphone off. This device is turning your words into text.");
      const problem = () => {
        if (valid(current)) cancel("Local transcription failed. Try again or choose an action below.");
      };
      try {
        current.worker = new win.Worker("/local-asr/worker.js", {type: "module"});
        current.worker.onerror = problem;
        current.worker.onmessageerror = problem;
        current.worker.onmessage = ({data}) => {
          if (!valid(current) || stage !== "transcribing") return;
          if (typeof data?.text !== "string" || data.text.length > 500 ||
              /[\u0000-\u001f\u007f-\u009f]/u.test(data.text)) {
            problem();
            return;
          }
          current.worker.terminate();
          current.worker = null;
          win.clearTimeout(current.timer);
          words.value = data.text.trim();
          stage = "review";
          update(words.value ? "Microphone off. Review the words before selecting an action." :
            "Microphone off. No words were recognized. Type a correction or choose an action below.");
          match();
          words.focus();
        };
        timed(current, problem, 180000);
        current.worker.postMessage({samples, sampleRate: 16000}, [samples.buffer]);
      } catch (_error) { problem(); }
    }
    function finish() {
      const current = job;
      if (!current || stage !== "listening") return;
      stage = "finishing";
      stopTracks(current.stream);
      current.stream = null;
      update("Microphone off. Preparing this response.");
      current.node.port.postMessage("finish");
      timed(current, () => cancel("The microphone stopped. Try again or choose an action below."), 2000);
    }
    async function listen() {
      if (!supported || revoked || !consent.checked || stage !== "off" || doc.hidden) return;
      const current = {request: new AbortController()};
      job = current;
      stage = "starting";
      doc.dispatchEvent(new Event("care4-dictation-start"));
      update("Checking microphone access. You can cancel with Discard.");
      try {
        current.context = new Context();
        const resume = current.context.resume();
        // Start audio from the user's activation. Observe rejections while eligibility is checked.
        resume.catch(() => {});
        timed(current, () => cancel("The request timed out. The microphone is off."), 45000);
        const allowed = await win.fetch("/local-asr/ready", {
          credentials: "same-origin", mode: "same-origin", cache: "no-store", redirect: "error",
          signal: current.request.signal,
        });
        if (!valid(current)) return;
        if (allowed.status !== 204 || current.context.sampleRate < 16000 || current.context.sampleRate > 192000) {
          cancel("Microphone input is unavailable for this turn. Choose an action below.");
          return;
        }
        update("Allow microphone access in your browser to start. Select Discard to cancel.");
        const stream = await win.navigator.mediaDevices.getUserMedia({
          audio: {channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false},
          video: false,
        });
        if (!valid(current)) { stopTracks(stream); return; }
        current.stream = stream;
        const opened = performance.now();
        update("Microphone on. Preparing local input. Select Discard to stop.");
        timed(current, () => cancel("The input did not start in time. Microphone off."), 12000);
        await Promise.all([resume, current.context.audioWorklet.addModule("/static/js/candidate-pcm-worklet.js")]);
        if (!valid(current)) return;
        current.node = new win.AudioWorkletNode(current.context, "care4-candidate-microphone", {
          channelCount: 1, channelCountMode: "explicit", outputChannelCount: [1],
        });
        current.node.port.onmessage = ({data}) => transcribe(current, data);
        current.node.onprocessorerror = () => {
          if (valid(current)) cancel("The microphone stopped. Choose an action below.");
        };
        for (const track of stream.getAudioTracks()) {
          track.addEventListener("ended", () => {
            if (valid(current) && stage === "listening") cancel("Your microphone disconnected. Audio discarded.");
          }, {once: true});
        }
        current.source = current.context.createMediaStreamSource(stream);
        current.source.connect(current.node);
        // The worklet never writes microphone samples to its output.
        current.node.connect(current.context.destination);
        stage = "listening";
        update("Microphone on. Speak now. Select Stop and transcribe, or Discard.");
        timed(current, finish, Math.max(0, 12000 - (performance.now() - opened)));
      } catch (_error) {
        if (valid(current)) cancel("Microphone input could not start. Check permission or choose an action below.");
      }
    }
    consent.checked = false;
    words.value = "";
    consent.disabled = !supported;
    update(supported ? "Microphone off." : "This browser cannot use local microphone input. Choose an action below.");
    consent.addEventListener("change", () => cancel(consent.checked ? "Ready. Select Start microphone." : "Microphone off. Input discarded."));
    start.addEventListener("click", listen);
    stop.addEventListener("click", finish);
    discard.addEventListener("click", () => cancel("Microphone off. Input discarded."));
    words.addEventListener("input", match);
    use.addEventListener("click", () => {
      if (stage !== "review" || !valid(job)) return;
      const result = matchAction(words.value, actions);
      if (!result) return;
      result.radio.checked = true;
      voiceQuestion = result.code.startsWith("ASK_") ? result.code : "";
      if (question) question.value = voiceQuestion;
      cancel("Selected " + result.label + ". Review your choice, then select Save response and continue.");
      result.radio.focus();
    });
    form.addEventListener("change", (event) => {
      if (!voiceQuestion || !question || event.target.name !== "action_codes") return;
      if (question.value === voiceQuestion) {
        const code = event.target.value;
        question.value = code.startsWith("ASK_") ? code : "";
      }
      voiceQuestion = "";
    });
    function leave() {
      consent.checked = false;
      cancel("Microphone off. Input discarded.");
    }
    function requireFreshPage() {
      revoked = true;
      consent.checked = false;
      consent.disabled = true;
      cancel("Reload this page to check current microphone access.");
    }
    doc.addEventListener("submit", leave, true);
    doc.addEventListener("visibilitychange", () => { if (doc.hidden) leave(); });
    doc.addEventListener("care4-speech-start", leave);
    panel.addEventListener("toggle", () => { if (!panel.open) leave(); });
    win.addEventListener("pagehide", leave);
    win.addEventListener("beforeunload", leave);
    win.addEventListener("pageshow", (event) => { if (event.persisted) requireFreshPage(); });
    if (win.BroadcastChannel) {
      try {
        const channel = new win.BroadcastChannel("care4-synthetic-speech-control");
        channel.onmessage = ({data}) => {
          if (data !== "CANCEL_ACTIVE_PLAYBACK") return;
          requireFreshPage();
        };
        win.addEventListener("pagehide", () => channel.close(), {once:true});
      } catch (_error) {
        // Each microphone activation still requires a new server permission check.
      }
    }
  }

  return {install, matchAction};
});
