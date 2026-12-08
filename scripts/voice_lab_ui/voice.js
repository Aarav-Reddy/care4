"use strict";

startVoicePage();

function startVoicePage() {
  const element = id => document.getElementById(id);
  const status = element("status");
  const revokeButton = element("withdraw");
  let key = "";
  let phase = "opening";
  let deadline = 0;
  let heartbeat;
  let expiry;
  let stageTimer;
  let checkingPair = false;
  let stream;
  let micContext;
  let input;
  let recorder;
  let playContext;
  let speaker;
  let playSequence = 0;
  let busyPlaying = false;
  const abort = new AbortController();
  const fields = ["adult", "self", "grant", "analysis", "synthesis"];
  function choicesValid() {
    return element("adult").checked && element("self").checked && element("grant").checked && (element("analysis").checked || element("synthesis").checked);
  }
  function announce(text, live = false) {
    status.textContent = text;
    status.dataset.recording = String(live);
  }
  function active() {
    const canSwitchApps = ["opening", "pairing", "choosing"].includes(phase);
    return phase !== "closed" && (!document.hidden || canSwitchApps) && (!deadline || Date.now() < deadline);
  }
  function render() {
    element("choices").disabled = phase !== "choosing";
    element("consent").disabled = phase !== "choosing" || !choicesValid();
    element("record").disabled = phase !== "ready";
    element("stop").disabled = phase !== "recording";
    element("stopAudio").disabled = !playContext;
  }
  function clearTracks(media) { media?.getTracks().forEach(track => track.stop()); }
  function releaseMic() {
    clearTimeout(stageTimer);
    clearTracks(stream);
    stream = null;
    input?.disconnect();
    input = null;
    if (recorder) {
      recorder.port.onmessage = null;
      recorder.port.close();
      recorder.disconnect();
      recorder = null;
    }
    micContext?.close().catch(() => {});
    micContext = null;
  }
  function stopAudio() {
    playSequence++;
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
  function send(route, token, body, type, extra = {}) {
    const headers = {Authorization: "Bearer " + token};
    if (type) headers["Content-Type"] = type;
    return fetch("/api/" + route, {method: "POST", headers, body, cache: "no-store",
      mode: "same-origin", redirect: "error", credentials: "omit", ...extra});
  }
  async function api(route, body, type) {
    if (!active()) throw new Error();
    const response = await send(route, key, body, type, {signal: abort.signal});
    if (!response.ok || !active()) throw new Error();
    return response;
  }
  function end(message) {
    if (phase === "closed") return;
    phase = "closed";
    abort.abort();
    clearInterval(heartbeat);
    clearTimeout(expiry);
    releaseMic();
    stopAudio();
    const oldKey = key;
    key = "";
    if (oldKey) send("withdraw", oldKey, undefined, undefined, {keepalive: true}).catch(() => {});
    for (const field of fields) element(field).checked = false;
    element("pairCode").textContent = "";
    element("pairing").hidden = true;
    element("mic").hidden = true;
    element("playback").hidden = true;
    element("prompt").textContent = "";
    element("result").textContent = "";
    element("phrases").replaceChildren();
    revokeButton.disabled = true;
    render();
    announce(message);
  }
  const closed = () => end("Microphone off. Session closed. Restart the local voice lab for a new session.");
  const failed = () => end("Microphone off. This session could not finish. Check local model availability and microphone access. Restart the lab to try again.");
  function emergencyTimer(action, ms) {
    clearTimeout(stageTimer);
    stageTimer = setTimeout(action, ms);
  }

  async function play(phraseId) {
    if (!active() || phase !== "fitted" || busyPlaying) return;
    stopAudio();
    const turn = ++playSequence;
    busyPlaying = true;
    let samples;
    try {
      const ctx = new AudioContext();
      playContext = ctx;
      render();
      await ctx.resume();
      if (!active() || turn !== playSequence) return;
      announce("Microphone off. Preparing synthetic playback on this device.");
      const reply = await api("play", phraseId, "text/plain;charset=UTF-8");
      samples = new Float32Array(await reply.arrayBuffer());
      if (!active() || turn !== playSequence) return;
      if (!samples.length || samples.length > 15 * 24000) throw new Error();
      const buffer = ctx.createBuffer(1, samples.length, 24000);
      buffer.copyToChannel(samples, 0);
      speaker = ctx.createBufferSource();
      speaker.buffer = buffer;
      speaker.connect(ctx.destination);
      speaker.onended = () => {
        if (turn !== playSequence) return;
        stopAudio();
        announce("Microphone off. Synthetic playback finished.");
      };
      speaker.start();
      announce("Microphone off. Playing an AI imitation of your voice.");
    } catch { if (turn === playSequence && phase !== "closed") failed(); }
    finally { samples?.fill(0); busyPlaying = false; }
  }

  async function fit(clip) {
    if (!(clip instanceof Float32Array)) { failed(); return; }
    try {
      if (!active() || !["recording", "stopping"].includes(phase)) return;
      releaseMic();
      phase = "fitting";
      render();
      announce("Microphone off. Checking the phrase and processing your choices on this device.");
      const submitted = api("fit", clip, "application/octet-stream");
      clip.fill(0); // Fetch has copied the request body. Release the browser capture now.
      const info = await (await submitted).json();
      if (!active()) return;
      phase = "fitted";
      const result = info.analysis;
      const names = {plain: "the model’s plain example", non_rhotic: "the example with a softer or absent final R",
        broad_a: "the example with a broad A"};
      if (result?.status === "match" && Object.hasOwn(names, result.match)) {
        element("result").textContent = "For " + result.feature + ", your pronunciation was closest to " + names[result.match] + ". This comparison can be wrong.";
      } else if (result) {
        element("result").textContent = "The model could not compare this word with enough confidence. " + result.reason;
      }
      for (const [id, text] of Object.entries(info.phrases)) {
        const button = document.createElement("button");
        button.textContent = text;
        button.addEventListener("click", () => play(id));
        element("phrases").append(button);
      }
      element("playback").hidden = Object.keys(info.phrases).length === 0;
      if (element("synthesis").checked && element("playback").hidden) {
        announce("Microphone off. The model could not fit a voice from this take. Playback is unavailable.");
      } else announce("Microphone off. Your local result is ready.");
      render();
    } catch { if (phase !== "closed") failed(); }
    finally { clip.fill(0); }
  }
  function finishTake() {
    if (phase !== "recording") return;
    phase = "stopping";
    clearTracks(stream);
    stream = null;
    render();
    announce("Microphone off. Finishing this take.");
    recorder.port.postMessage("finish");
    emergencyTimer(failed, 2000);
  }
  async function record() {
    if (!active() || phase !== "ready") return;
    phase = "starting";
    render();
    announce("Microphone off. Checking access. You can withdraw now.");
    emergencyTimer(failed, 20000);
    try {
      const ctx = new AudioContext();
      micContext = ctx;
      if (ctx.sampleRate < 16000 || ctx.sampleRate > 192000) throw new Error();
      await ctx.resume();
      if (!active()) return;
      await ctx.audioWorklet.addModule("/microphone.js");
      if (!active()) return;
      const acquired = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1, echoCancellation: false,
        noiseSuppression: false, autoGainControl: false}, video: false});
      if (!active() || phase !== "starting") { clearTracks(acquired); return; }
      stream = acquired;
      phase = "recording";
      announce("Microphone on. Say the displayed phrase. Select Stop when you finish.", true);
      recorder = new AudioWorkletNode(ctx, "care4-candidate-microphone", {channelCount: 1, channelCountMode: "explicit",
        outputChannelCount: [1], processorOptions: {maxSeconds: 4}});
      recorder.port.onmessage = ({data}) => { void fit(data); };
      recorder.onprocessorerror = failed;
      for (const track of stream.getAudioTracks()) track.addEventListener("ended", failed, {once: true});
      input = ctx.createMediaStreamSource(stream);
      input.connect(recorder);
      recorder.connect(ctx.destination); // The processor leaves the output silent.
      render();
      emergencyTimer(finishTake, 4000);
    } catch { if (phase !== "closed") failed(); }
  }
  async function consent() {
    if (phase !== "choosing" || !choicesValid() || !active()) return;
    phase = "confirming";
    render();
    try {
      const purpose = element("analysis").checked ? (element("synthesis").checked ? "both" : "analysis") : "synthesis";
      const info = await (await api("consent", element("choices").dataset.notice + ":adult-self:" + purpose, "text/plain;charset=UTF-8")).json();
      if (!active()) return;
      element("prompt").textContent = info.prompt;
      element("mic").hidden = false;
      phase = "ready";
      render();
      announce("Microphone off. Read the phrase before starting.");
      element("record").focus();
    } catch { if (phase !== "closed") failed(); }
  }
  async function confirmPair() {
    if (!active() || document.hidden || phase !== "pairing" || checkingPair) return;
    checkingPair = true;
    clearTimeout(stageTimer);
    try {
      const reply = await send("claim", key);
      if (reply.status === 202 || reply.status === 429) {
        if (active() && !document.hidden) emergencyTimer(confirmPair, 1500);
        return;
      }
      if (!reply.ok) throw new Error();
      const info = await reply.json();
      if (!active()) {
        send("withdraw", info.key, undefined, undefined, {keepalive: true}).catch(() => {});
        return;
      }
      key = info.key;
      clearTimeout(expiry);
      element("pairing").hidden = true;
      element("pairCode").textContent = "";
      deadline = Date.now() + info.lifetime;
      expiry = setTimeout(closed, info.lifetime);
      heartbeat = setInterval(() => { api("heartbeat").catch(closed); }, 4000);
      phase = "choosing";
      render();
      announce("Microphone off. Choose which features you want to use.");
    } catch { if (phase !== "closed") closed(); }
    finally { checkingPair = false; }
  }
  async function pair() {
    if (!active()) { closed(); return; }
    try {
      const bytes = crypto.getRandomValues(new Uint8Array(32));
      key = btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
      bytes.fill(0);
      const info = await (await api("pair")).json();
      if (!active()) return;
      phase = "pairing";
      element("pairCode").textContent = info.code;
      element("pairing").hidden = false;
      deadline = Date.now() + info.waitMs;
      expiry = setTimeout(closed, info.waitMs);
      announce("Microphone off. Enter the pairing code in the terminal that started Care4.");
      await confirmPair();
    } catch { if (phase !== "closed") closed(); }
  }
  for (const field of fields) element(field).addEventListener("change", render);
  element("consent").addEventListener("click", consent);
  element("record").addEventListener("click", record);
  element("stop").addEventListener("click", finishTake);
  element("stopAudio").addEventListener("click", () => { stopAudio(); announce("Microphone off. Playback stopped."); });
  revokeButton.addEventListener("click", closed);
  element("textPractice").addEventListener("toggle", () => { if (element("textPractice").open) closed(); });
  window.addEventListener("pagehide", closed);
  document.addEventListener("visibilitychange", () => {
    if (deadline && Date.now() >= deadline) { closed(); return; }
    if (document.hidden) {
      if (phase === "pairing") clearTimeout(stageTimer);
      else if (!["opening", "choosing"].includes(phase)) closed();
    } else if (phase === "pairing") void confirmPair();
  });
  pair();
}
