"use strict";

function privateVoicePage(doc, win) {
  const root = doc.getElementById("voice-practice");
  if (!root) return;
  const el = id => doc.getElementById("voice-" + id);
  const trialChoice = root.dataset.modelTrial === "1" ? el("trial") : null;
  const csrf = root.querySelector("[name=csrfmiddlewaretoken]").value;
  const base = new URL(root.dataset.endpoint, win.location.origin);
  if (base.origin !== win.location.origin || !base.pathname.endsWith("/enroll/")) return;
  const aborter = new AbortController();
  let phase = "choices";
  let key = "";
  let ends = 0;
  let heartbeat;
  let expiry;
  let micTimer;
  let micContext;
  let source;
  let recorder;
  let stream;
  let playContext;
  let speaker;
  let sequence = 0;
  let pendingPlay = false;
  let comparison = null;
  let pairedAudio = null;

  function active() {
    return phase !== "closed" && !doc.hidden && (!ends || Date.now() < ends);
  }
  function say(text) { el("status").textContent = text; }
  function render() {
    el("choices").disabled = phase !== "choices";
    el("extended").disabled = phase !== "choices" || !el("synthesis").checked;
    if (!el("synthesis").checked) el("extended").checked = false;
    el("compare").disabled = phase !== "choices" || !el("extended").checked;
    if (!el("extended").checked) el("compare").checked = false;
    if (trialChoice) {
      trialChoice.disabled = phase !== "choices" || !el("compare").checked;
      if (!el("compare").checked) trialChoice.checked = false;
    }
    el("begin").disabled = phase !== "choices" || !el("self").checked || !el("grant").checked ||
      !(el("analysis").checked || el("synthesis").checked);
    el("withdraw").disabled = phase === "choices" || phase === "closed";
    el("record").disabled = phase !== "ready";
    el("stop").disabled = phase !== "recording";
    el("play").disabled = phase !== "fitted" || !el("text").value.trim() || pendingPlay || Boolean(pairedAudio);
    for (const arm of ["two", "six"]) el("play-" + arm).disabled = !pairedAudio?.[arm]?.length || pendingPlay;
    el("silence").disabled = !playContext;
  }
  function request(route, token, body, type, extra = {}) {
    const headers = {"X-CSRFToken": csrf, "X-Care4-Voice-Tab": token};
    if (type) headers["Content-Type"] = type;
    const path = base.pathname.slice(0, -"enroll/".length) + route + "/";
    return win.fetch(path, {method: "POST", credentials: "same-origin", cache: "no-store",
      mode: "same-origin", redirect: "error", headers, body, ...extra});
  }
  function stopTracks(media) { media?.getTracks().forEach(track => track.stop()); }
  function releaseMic() {
    win.clearTimeout(micTimer);
    stopTracks(stream);
    stream = null;
    source?.disconnect();
    source = null;
    if (recorder) {
      recorder.port.onmessage = null;
      recorder.onprocessorerror = null;
      recorder.port.close();
      recorder.disconnect();
      recorder = null;
    }
    micContext?.close().catch(() => {});
    micContext = null;
  }
  function stopAudio() {
    sequence++;
    if (speaker) {
      speaker.onended = null;
      speaker.stop();
      speaker.disconnect();
      speaker.buffer?.getChannelData(0).fill(0);
      speaker = null;
    }
    playContext?.close().catch(() => {});
    playContext = null;
    render();
  }
  function clearPair() {
    if (pairedAudio) for (const audio of Object.values(pairedAudio)) audio.fill(0);
    pairedAudio = null;
    el("versions").hidden = true;
  }
  function withdraw(token) {
    if (token) request("withdraw", token, undefined, undefined, {keepalive: true}).catch(() => {});
  }
  function close(message) {
    if (phase === "closed") return;
    phase = "closed";
    aborter.abort();
    win.clearInterval(heartbeat);
    win.clearTimeout(expiry);
    releaseMic();
    stopAudio();
    clearPair();
    comparison = null;
    withdraw(key);
    key = "";
    for (const name of ["self", "analysis", "synthesis", "extended", "compare", "grant"]) el(name).checked = false;
    if (trialChoice) trialChoice.checked = false;
    for (const name of ["reading", "results", "playback", "enrollment"]) el(name).hidden = true;
    el("features").replaceChildren();
    el("reference").textContent = "";
    el("enrollment").textContent = "";
    el("prompt").textContent = "";
    el("text").value = "";
    render();
    say(message);
  }
  const ended = () => close("Microphone off. You withdrew. Reload this page to start again.");
  const expired = () => close("Microphone off. The five-minute session expired. Reload to start again.");
  const hidden = () => close("Microphone off. Practice ended when you left this page. Reload to start again.");
  const modelUnavailable = () => close("Microphone off. A local voice model could not run. Ask your Care4 operator to check KittenTTS and Wav2Vec2. Imitation also requires OpenVoice V2 and its Python runtime. Reload after setup.");
  const failed = () => close("Microphone off. Care4 could not complete this session. Check the local models and microphone, then reload to try again.");
  function showPrompt(info) {
    phase = "ready";
    el("reading").hidden = false;
    el("progress").textContent = "Reading " + info.reading + " of " + info.total;
    el("prompt").textContent = info.prompt;
    say("Microphone off. Read the sentence before starting.");
    render();
    el("record").focus();
  }
  async function enroll() {
    if (el("begin").disabled || !active()) return;
    const purpose = el("analysis").checked ? (el("synthesis").checked ? "both" : "analysis") : "synthesis";
    let grant = "v3:adult-self:" + purpose;
    if (el("synthesis").checked && el("extended").checked) {
      grant = (el("compare").checked ? "v5:adult-self:compare-" : "v4:adult-self:extended-") + purpose;
      if (el("compare").checked && trialChoice?.checked) grant = "v6:adult-self:trial-compare-" + purpose;
    }
    phase = "enrolling";
    render();
    try {
      const reply = await request("enroll", "", grant, "text/plain");
      if (!reply.ok) {
        if (reply.status === 503) {
          const info = await reply.json().catch(() => ({}));
          if (!active()) return;
          if (info.code === "converter_unavailable") {
            phase = "choices";
            el("synthesis").checked = false;
            render();
            say("Microphone off. OpenVoice V2 or its Python runtime is missing. Ask your Care4 operator to complete voice model setup. You can choose pronunciation alone.");
            return;
          }
          return modelUnavailable();
        }
        if (reply.status === 409) return close("A private voice session is already open. Close it before starting another.");
        throw new Error();
      }
      const info = await reply.json();
      if (!active()) { withdraw(info.key); return; }
      key = info.key;
      ends = Date.now() + info.lifetime * 1000;
      expiry = win.setTimeout(expired, info.lifetime * 1000);
      heartbeat = win.setInterval(async () => {
        if (!active()) { if (doc.hidden) hidden(); else expired(); return; }
        try {
          const beat = await request("heartbeat", key, undefined, undefined, {signal: aborter.signal});
          if (!beat.ok) failed();
        } catch { if (phase !== "closed") failed(); }
      }, 5000);
      showPrompt(info);
    } catch { if (phase !== "closed") failed(); }
  }
  const labels = {
    r_present: "final R present", r_absent: "final R absent",
    short_a: "short A", broad_a: "broad A",
  };
  function showResults(analysis) {
    el("results").hidden = !analysis;
    el("reference").textContent = "";
    if (!analysis) return;
    const ref = analysis.reference;
    if (ref?.status === "match" && ref.label) {
      el("reference").textContent = "Among 16 English accent reference groups, the closest acoustic match was “" + ref.label + "”. " +
        "Care4 compared " + ref.readings + (ref.readings === 1 ? " reading. " : " readings. ") + ref.reason;
    } else {
      const prefix = ref?.status === "uncertain" ? "No clear reference group match." : "Whole-reading comparison unavailable.";
      el("reference").textContent = prefix + (ref?.reason ? " " + ref.reason : "") +
        (ref?.status === "unavailable" ? " Ask your Care4 operator to check the local CommonAccent model installation." : "");
    }
    const features = el("features");
    features.replaceChildren();
    const summary = doc.createElement("p");
    summary.textContent = analysis.reason;
    features.append(summary);
    for (const feature of analysis.features || []) {
      const row = doc.createElement("p");
      const evidence = feature.words.map(item => {
        const note = item.alignment === "vowel_spelling" ? ", vowel spelling differed" :
          item.alignment === "unconfirmed" ? ", word unconfirmed" : "";
        return item.word + " (" + (labels[item.decision] || "uncertain") + note + ")";
      }).join(", ");
      row.textContent = feature.label + " — " + (labels[feature.decision] || "uncertain") + ". " + evidence;
      features.append(row);
    }
  }
  async function submit(samples) {
    if (!(samples instanceof Float32Array)) { failed(); return; }
    try {
      if (!active() || !["recording", "stopping"].includes(phase)) return;
      phase = "fitting";
      releaseMic();
      render();
      say("Microphone off. Care4 is processing your readings on this device.");
      const sent = request("reading", key, samples, "application/octet-stream", {signal: aborter.signal});
      samples.fill(0);
      const reply = await sent;
      if (reply.status === 503 && active()) { modelUnavailable(); return; }
      if (!reply.ok) throw new Error();
      const info = await reply.json();
      if (!active()) return;
      if (info.prompt) { showPrompt(info); return; }
      phase = "fitted";
      el("reading").hidden = true;
      showResults(info.analysis);
      if (info.enrollment) {
        el("enrollment").hidden = false;
        const {used, verified, submitted} = info.enrollment;
        el("enrollment").textContent = used ? "Care4 used " + used + " of " + submitted + " readings for your voice." :
          "Care4 confirmed " + verified + " of " + submitted + " readings. It could not fit the extended voice.";
      }
      if (el("compare").checked) {
        const arms = info.comparison;
        if (typeof arms?.two !== "boolean" || typeof arms.six !== "boolean" ||
            Boolean(arms.two || arms.six) !== info.canPlay ||
            Boolean(arms.experimentalSix) !== Boolean(trialChoice?.checked)) throw new Error();
        comparison = arms;
        el("play").textContent = "Generate versions of this sentence";
        if (arms.experimentalSix) el("play-six").textContent = "Play experimental six-reading voice";
        if (arms.two && arms.six) el("enrollment").textContent += " Both voices are available for comparison.";
        else if (arms.two) el("enrollment").textContent += " Only the two-reading voice is available.";
        else if (arms.six) el("enrollment").textContent += " Only the six-reading voice is available.";
      }
      el("playback").hidden = !info.canPlay;
      say(info.canPlay ? "Microphone off. Your voice is ready. Type a new sentence." :
        (el("synthesis").checked ? "Microphone off. Care4 could not fit a voice to these readings." : "Microphone off. Your pronunciation results are ready."));
      render();
      if (info.canPlay) el("text").focus();
    } catch { if (phase !== "closed") failed(); }
    finally { samples.fill(0); }
  }
  function finish() {
    if (phase !== "recording") return;
    phase = "stopping";
    stopTracks(stream);
    stream = null;
    win.clearTimeout(micTimer);
    recorder.port.postMessage("finish");
    micTimer = win.setTimeout(failed, 2000);
    say("Microphone off. Finishing this reading.");
    render();
  }
  async function record() {
    if (phase !== "ready" || !active()) return;
    phase = "starting";
    render();
    say("Microphone off. Checking microphone access.");
    micTimer = win.setTimeout(failed, 20000);
    try {
      const ctx = new win.AudioContext();
      micContext = ctx;
      if (ctx.sampleRate < 16000 || ctx.sampleRate > 192000) throw new Error();
      await ctx.resume();
      if (!active()) return;
      await ctx.audioWorklet.addModule(root.dataset.worklet);
      if (!active()) return;
      const acquired = await win.navigator.mediaDevices.getUserMedia({audio: {channelCount: 1,
        echoCancellation: false, noiseSuppression: false, autoGainControl: false}, video: false});
      if (!active() || phase !== "starting") { stopTracks(acquired); return; }
      stream = acquired;
      phase = "recording";
      recorder = new win.AudioWorkletNode(ctx, "care4-candidate-microphone", {channelCount: 1,
        channelCountMode: "explicit", outputChannelCount: [1], processorOptions: {maxSeconds: 6}});
      recorder.port.onmessage = ({data}) => { void submit(data); };
      recorder.onprocessorerror = failed;
      for (const track of stream.getAudioTracks()) track.addEventListener("ended", failed, {once: true});
      source = ctx.createMediaStreamSource(stream);
      source.connect(recorder);
      recorder.connect(ctx.destination);
      win.clearTimeout(micTimer);
      micTimer = win.setTimeout(finish, 6000);
      say("Microphone on. Read the sentence, then select Stop.");
      render();
    } catch { if (phase !== "closed") failed(); }
  }
  async function preparePair() {
    if (!(comparison?.two || comparison?.six) || phase !== "fitted" || !active() ||
        pairedAudio || pendingPlay || !el("text").value.trim()) return;
    stopAudio();
    clearPair();
    const turn = ++sequence;
    pendingPlay = true;
    render();
    say("Microphone off. Preparing each available voice for this sentence.");
    let bytes;
    try {
      const reply = await request("compare", key, el("text").value.trim(), "text/plain", {signal: aborter.signal});
      if (!active() || turn !== sequence) return;
      if (reply.status === 503) return modelUnavailable();
      if (reply.status === 422) {
        say("Care4 could not read that sentence. Try a shorter English sentence.");
        return;
      }
      if (!reply.ok) throw new Error();
      bytes = new Uint8Array(await reply.arrayBuffer());
      if (!active() || turn !== sequence) return;
      if (bytes.length <= 8 || bytes.length > 8 + 2*30*24000*4) throw new Error();
      const sizes = new DataView(bytes.buffer);
      const two = sizes.getUint32(0), six = sizes.getUint32(4);
      if (two + six !== bytes.length - 8 || [two,six].some(n => n % 4 || n > 30*24000*4) ||
          Boolean(two) !== comparison.two || Boolean(six) !== comparison.six) throw new Error();
      const next = {two:new Float32Array(bytes.buffer, 8, two/4), six:new Float32Array(bytes.buffer, 8+two, six/4)};
      if (Object.values(next).some(a => !a.every(v => Number.isFinite(v) && Math.abs(v) <= 1))) throw new Error();
      pairedAudio = next;
      bytes = null;
      el("versions").hidden = false;
      say("Microphone off. Select a version to hear it. Editing the sentence clears these clips.");
    } catch { if (turn === sequence && phase !== "closed") failed(); }
    finally {
      bytes?.fill(0);
      pendingPlay = false;
      render();
      if (pairedAudio) el(comparison.two ? "play-two" : "play-six").focus();
    }
  }
  async function play(arm) {
    if (phase !== "fitted" || el("playback").hidden || pendingPlay || !active()) return;
    if (comparison && !pairedAudio?.[arm]?.length) return;
    stopAudio();
    const turn = ++sequence;
    pendingPlay = true;
    let samples;
    try {
      const ctx = new win.AudioContext();
      playContext = ctx;
      render();
      await ctx.resume();
      if (!active() || turn !== sequence) return;
      say("Microphone off. Preparing synthetic playback.");
      if (comparison) {
        samples = pairedAudio[arm].slice();
      } else {
        const reply = await request("play", key, el("text").value.trim(), "text/plain", {signal: aborter.signal});
        if (!active() || turn !== sequence) return;
        if (reply.status === 503) { modelUnavailable(); return; }
        if (reply.status === 422) {
          stopAudio();
          say("Care4 could not read that sentence. Try a shorter English sentence using words and simple punctuation.");
          return;
        }
        if (!reply.ok) throw new Error();
        samples = new Float32Array(await reply.arrayBuffer());
      }
      if (!active() || turn !== sequence) return;
      if (!samples.length || samples.length > 30 * 24000) throw new Error();
      const buffer = ctx.createBuffer(1, samples.length, 24000);
      buffer.copyToChannel(samples, 0);
      speaker = ctx.createBufferSource();
      speaker.buffer = buffer;
      speaker.connect(ctx.destination);
      speaker.onended = () => {
        if (turn !== sequence) return;
        stopAudio();
        say("Microphone off. Synthetic playback finished.");
      };
      speaker.start();
      const label = arm === "six" && comparison?.experimentalSix ? "experimental six" : arm;
      say(comparison ? "Microphone off. Playing the " + label + "-reading AI voice." : "Microphone off. Playing the AI imitation of your voice.");
    } catch { if (turn === sequence && phase !== "closed") failed(); }
    finally { samples?.fill(0); pendingPlay = false; render(); }
  }

  for (const name of ["self", "analysis", "synthesis", "extended", "compare", "grant"]) el(name).addEventListener("change", render);
  trialChoice?.addEventListener("change", render);
  el("begin").addEventListener("click", enroll);
  el("record").addEventListener("click", record);
  el("stop").addEventListener("click", finish);
  el("play").addEventListener("click", () => comparison ? preparePair() : play());
  for (const arm of ["two", "six"]) el("play-" + arm).addEventListener("click", () => play(arm));
  el("silence").addEventListener("click", () => { stopAudio(); say("Synthetic playback stopped."); });
  el("text").addEventListener("input", () => {
    if (comparison) {
      stopAudio();
      clearPair();
      say("Microphone off. Generate versions of the new sentence.");
    }
    render();
  });
  el("withdraw").addEventListener("click", ended);
  el("text-only").addEventListener("toggle", () => { if (el("text-only").open && phase !== "choices") close("Microphone off. You switched to text practice."); });
  doc.addEventListener("visibilitychange", () => { if (doc.hidden && phase !== "choices") hidden(); });
  win.addEventListener("pagehide", hidden);
  render();
}

if (typeof module !== "undefined" && module.exports) module.exports = {privateVoicePage};
if (typeof document !== "undefined") privateVoicePage(document, window);
