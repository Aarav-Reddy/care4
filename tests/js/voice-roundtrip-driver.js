"use strict";

// Called only by tests/browser_voice_roundtrip.py with disposable synthetic fixtures.
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {readFileSync} = require("node:fs");
const {once} = require("node:events");
const {setTimeout: wait} = require("node:timers/promises");
const input = JSON.parse(readFileSync(0, "utf8"));
const chrome = spawn(input.chrome, [
  "--headless=new", "--disable-background-networking", "--disable-component-update",
  "--disable-sync", "--disable-breakpad", "--disable-crash-reporter", "--no-first-run",
  "--no-default-browser-check", "--password-store=basic", "--use-mock-keychain",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
  "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
  ...(input.audio ? ["--use-file-for-fake-audio-capture=" + input.audio] : []), "--user-data-dir=" + input.profile,
  "--remote-debugging-pipe", "about:blank",
], {stdio:["ignore","ignore","ignore","pipe","pipe"]});

const exited = once(chrome, "exit");
const pending = new Map(), assets = new Set(), failures = [];
let sequence = 0, buffer = "", tab, confirmations = 0;
function rpc(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++sequence;
    const deadline = setTimeout(() => reject(Error("Timeout on " + method)), 18000);
    pending.set(id, message => {
      clearTimeout(deadline);
      message.error ? reject(Error(method + " failed")) : resolve(message.result);
    });
    chrome.stdio[3].write(JSON.stringify({id, method, params, sessionId}) + String.fromCharCode(0));
  });
}
function observe(event) {
  if (event.id) {
    pending.get(event.id)?.(event);
    pending.delete(event.id);
    return;
  }
  if (event.method === "Target.attachedToTarget") {
    const target = event.params.sessionId, type = event.params.targetInfo.type;
    const prepare = type === "worker" ? rpc("Network.enable", {}, target) : Promise.resolve();
    // AudioWorklet and dedicated worker targets can both pause during CDP attachment.
    prepare.catch(() => failures.push("Network instrumentation failed"))
      .then(() => rpc("Runtime.runIfWaitingForDebugger", {}, target))
      .catch(() => failures.push("Browser instrumentation failed"));
  }
  if (event.method === "Network.responseReceived") {
    const url = new URL(event.params.response.url);
    if (url.pathname === input.path && event.params.type === "Document") console.log("Interview page",event.params.response.status);
    if (url.pathname.startsWith("/local-") || url.pathname.endsWith("worklet.js")) {
      assets.add(url.pathname + " " + event.params.response.status);
    }
  }
  if (event.method !== "Network.requestWillBeSent") return;
  const req = event.params.request;
  const url = new URL(req.url);
  if (["http:", "https:", "ws:", "wss:"].includes(url.protocol) && url.origin !== input.origin) {
    failures.push("External request");
  }
  if (req.method !== "POST") return;
  const form = new URLSearchParams(req.postData || "");
  console.log("Interview submission",form.get("action") === "turn" ? "turn" : "session control");
  if (url.pathname !== input.path || !["resume", "turn"].includes(form.get("action"))) {
    failures.push("Unexpected POST");
  }
  if (form.get("action") === "turn") {
    confirmations++;
    const allowed = ["action", "csrfmiddlewaretoken", "action_codes", "rationale", "question_code",
      "expected_revision", "request_token"];
    if ([...form.keys()].some(key => !allowed.includes(key)) || form.get("rationale") !== "" ||
        form.get("action_codes") !== input.action ||
        [...form.values()].some(value => value.toLowerCase().includes(input.phrase.slice(0,-1).toLowerCase()))) {
      failures.push("Unexpected response fields");
    }
  }
}
chrome.stdio[4].setEncoding("utf8").on("data", chunk => {
  buffer += chunk;
  let end;
  while ((end = buffer.indexOf(String.fromCharCode(0))) >= 0) {
    observe(JSON.parse(buffer.slice(0, end)));
    buffer = buffer.slice(end + 1);
  }
});
async function evaluate(expression) {
  const result = await rpc("Runtime.evaluate", {expression, returnByValue:true}, tab);
  if (result.exceptionDetails) throw Error("Browser evaluation failed");
  return result.result.value;
}
async function until(condition, label, seconds = 25) {
  const limit = Date.now() + seconds * 1000;
  let lastStatus;
  do {
    if (await evaluate(condition)) return;
    if (label === "microphone start") {
      const status = await evaluate('document.querySelector("[data-dictation-status]")?.textContent');
      if (status && status !== lastStatus) { console.log("Microphone status:",status); lastStatus = status; }
    }
    await wait(250);
  } while (Date.now() < limit);
  throw Error(label + " timed out");
}
async function click(selector) {
  const point = await evaluate(`(() => {
    const e = document.querySelector(${JSON.stringify(selector)});
    if (!e || e.disabled) return null;
    e.scrollIntoView({block:"center",behavior:"instant"});
    const r=e.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
    return e.contains(document.elementFromPoint(x,y)) ? {x,y} : null;
  })()`);
  assert.ok(point, "Control unavailable: " + selector);
  for (const type of ["mousePressed", "mouseReleased"]) {
    await rpc("Input.dispatchMouseEvent", {type,...point,button:"left",clickCount:1}, tab);
  }
}
function syntheticClip() {
  const wave = readFileSync(input.audio);
  for (let at=12; at+8<=wave.length;) {
    const size=wave.readUInt32LE(at+4);
    if (wave.toString("ascii",at,at+4)==="data") return wave.subarray(at+8,at+8+size).toString("base64");
    at+=8+size+(size%2);
  }
  throw Error("Missing synthetic WAV samples");
}
const probe = `(() => {
  const q = window.voiceQA = {ended:0, spoken:[], tracks:[], clips:[], pcm:[], violations:0, contexts:[]};
  const resume = AudioContext.prototype.resume;
  AudioContext.prototype.resume = function(...args) {
    q.contexts.push(this);
    return resume.apply(this,args);
  };
  document.addEventListener("securitypolicyviolation", () => q.violations++);
  const get = MediaDevices.prototype.getUserMedia;
  MediaDevices.prototype.getUserMedia = async function(...args) {
    const result = await get.apply(this,args);
    q.tracks.push(...result.getTracks());
    const fixture = ${input.virtual ? JSON.stringify(syntheticClip()) : "null"};
    if (fixture !== null) {
      // Verify the native permission flow first. Drive a separate real MediaStream
      // with known audio to isolate headless fake-device behavior.
      result.getTracks().forEach(track => track.stop());
      const ctx = new AudioContext();
      const bytes = Uint8Array.from(atob(fixture), char => char.charCodeAt(0));
      const samples = new Int16Array(bytes.buffer);
      const pcm = ctx.createBuffer(1,samples.length,44100);
      pcm.copyToChannel(Float32Array.from(samples,x=>x/32768),0);
      const source = ctx.createBufferSource(), dest=ctx.createMediaStreamDestination();
      source.buffer=pcm;
      source.connect(dest);
      await ctx.resume();
      source.start();
      const [track]=dest.stream.getAudioTracks();
      q.virtualTrack=track;
      const stop=track.stop.bind(track);
      track.stop=()=>{stop();source.stop();ctx.close().catch(()=>{});};
      return dest.stream;
    }
    return result;
  };
  const send = Worker.prototype.postMessage;
  Worker.prototype.postMessage = function(message,...rest) {
    if (message.samples) {
      let power=0,peak=0;
      for (const sample of message.samples) {power+=sample*sample;peak=Math.max(peak,Math.abs(sample));}
      q.clips.push({count:message.samples.length,rate:message.sampleRate,bytes:message.samples.buffer.byteLength,
        rms:Math.sqrt(power/message.samples.length),peak});
    } else if (typeof message.text === "string") {
      const plan=JSON.parse(document.querySelector("#care4-local-synthetic-speech-plan").textContent);
      q.spoken.push(q.spoken.length ? message.text === plan.chunks[q.spoken.length-1]?.text :
        message.text === window.Care4SyntheticSpeechCore.AUDIBLE_DISCLOSURE);
    }
    return send.call(this,message,...rest);
  };
  const start=AudioBufferSourceNode.prototype.start;
  AudioBufferSourceNode.prototype.start=function(...args) {
    const channel=this.buffer.getChannelData(0);
    q.pcm.push(channel.length > 1000 && this.buffer.sampleRate === 24000 &&
      channel.some(sample => Math.abs(sample) > 0.015));
    this.addEventListener("ended",()=>q.ended++,{once:true});
    return start.apply(this,args);
  };
})();`;

async function exercise() {
  const {targetId} = await rpc("Target.createTarget", {url:"about:blank"});
  tab = (await rpc("Target.attachToTarget", {targetId,flatten:true})).sessionId;
  for (const method of ["Network.enable","Page.enable","Runtime.enable"]) await rpc(method, {}, tab);
  if (input.diagnostic) {
    await rpc("Page.navigate",{url:input.origin + "/"},tab);
    await until('document.readyState === "complete" && !!document.querySelector("button")',"diagnostic page");
    await evaluate(`document.querySelector("button").addEventListener("click",async()=>{
      const ctx=new AudioContext(); let stream;
      try {
        await ctx.resume();
        stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:false,
          autoGainControl:false,noiseSuppression:false},video:false});
        const track=stream.getAudioTracks()[0],settings=track.getSettings();
        const source=ctx.createMediaStreamSource(stream), analyser=ctx.createAnalyser(), gain=ctx.createGain();
        gain.gain.value=0;source.connect(analyser);analyser.connect(gain);gain.connect(ctx.destination);
        const samples=new Float32Array(analyser.fftSize), end=performance.now()+5000;
        let peak=0,polls=0;
        while(performance.now()<end) {
          analyser.getFloatTimeDomainData(samples);
          for(const value of samples) peak=Math.max(peak,Math.abs(value));
          polls++;await new Promise(r=>setTimeout(r,20));
        }
        window.diagnostic={peak,polls,contextRate:ctx.sampleRate,trackRate:settings.sampleRate,
          channels:settings.channelCount,enabled:track.enabled,muted:track.muted};
      } catch {window.diagnostic={failed:true};}
      finally {stream?.getTracks().forEach(t=>t.stop());await ctx.close();}
    })`);
    await click("button");
    await until('!!window.diagnostic',"native pre-worklet signal",20);
    const result=await evaluate("window.diagnostic");
    assert.ok(!result.failed && result.polls>10);
    assert.deepEqual(failures,[]);
    console.log("Chrome native pre-worklet analyser;",input.source,result);
    return;
  }
  await rpc("Target.setAutoAttach",{autoAttach:true,waitForDebuggerOnStart:true,flatten:true},tab);
  await rpc("Page.addScriptToEvaluateOnNewDocument",{source:probe},tab);
  const result = await rpc("Network.setCookie",{url:input.origin,name:input.cookieName,value:input.cookieValue,
    httpOnly:true,sameSite:"Lax"},tab);
  assert.equal(result.success,true);
  await rpc("Page.navigate",{url:input.origin + input.path},tab);
  if (input.index === 0) {
    await until('document.readyState === "complete" && !!document.querySelector("button[value=resume]")',"candidate resume");
    await click("button[value=resume]");
  }
  await until('document.readyState === "complete" && !!document.querySelector("[data-candidate-dictation]")',"dictation permission");
  console.log("Eligible candidate dictation controls available");
  await click("[data-candidate-dictation] summary");
  assert.equal(await evaluate('document.querySelector("[data-dictation-consent]").checked'),false);
  assert.equal(await evaluate("window.voiceQA.tracks.length"),0);
  await click("[data-dictation-consent]");
  await click("[data-dictation-start]");
  await until('!document.querySelector("[data-dictation-stop]").disabled || !document.querySelector("[data-dictation-start]").disabled',"microphone start", 55);
  assert.equal(await evaluate('document.querySelector("[data-dictation-stop]").disabled'), false, "microphone unavailable");
  console.log("Synthetic file microphone active");
  await wait(3600);
  await click("[data-dictation-stop]");
  await until('!document.querySelector("[data-dictation-review]").hidden || !document.querySelector("[data-dictation-start]").disabled',
    "offline recognition", 190);
  const heard = await evaluate('document.querySelector("[data-dictation-text]").value');
  console.log("Local recognition returned for review:", Boolean(heard));
  const canonical = text => text.toLowerCase().replace(/[.,!?]/gu,"").trim();
  const phrase=canonical(input.phrase), recognized=canonical(heard);
  if (!input.virtual && recognized!==phrase && (" "+recognized+" ").includes(" "+phrase+" ")) {
    // The Chrome file device loops. Review an accurately recognized phrase and remove repeats.
    const begin=recognized.indexOf(phrase);
    await evaluate(`(() => {const t=document.querySelector("[data-dictation-text]");
      t.value=t.value.slice(${begin},${begin+phrase.length});
      t.dispatchEvent(new Event("input",{bubbles:true}));return true;})()`);
    assert.equal(canonical(await evaluate('document.querySelector("[data-dictation-text]").value')),phrase);
    console.log("Reviewed one full recognized phrase from the looped microphone fixture.");
  } else {
    assert.equal(recognized,phrase,"synthetic microphone transcription");
  }
  assert.deepEqual(await evaluate("window.voiceQA.tracks.map(t=>[t.kind,t.readyState])"),[["audio","ended"]]);
  if (input.virtual) assert.equal(await evaluate("window.voiceQA.virtualTrack.readyState"),"ended");
  assert.equal(await evaluate('!!document.querySelector("input[name=action_codes]:checked")'),false);
  assert.ok(await evaluate("window.voiceQA.clips.length === 1 && window.voiceQA.clips[0].rate === 16000 && window.voiceQA.clips[0].count <= 192000"));
  assert.equal(confirmations,0);
  await click("[data-dictation-use]");
  assert.equal(await evaluate('document.querySelector("input[name=action_codes]:checked").value'),input.action);
  assert.equal(await evaluate('document.querySelector("[name=question_code]").value'),
    input.action.startsWith("ASK_") ? input.action : "");
  assert.equal(await evaluate('document.querySelector("[data-dictation-text]").value'),"");
  assert.equal(confirmations,0);
  await click("button[value=turn]");
  await until('document.readyState === "complete" && document.querySelectorAll(".interaction-history li").length >= ' + (input.index+1),
    "confirmed structured turn");
  assert.equal(confirmations,1);
  const reply = await evaluate('document.querySelector("[data-synthetic-speech-display]").textContent');
  assert.equal(reply, input.index === 0 ? "Thank you for listening. I'd like to finish what I'm doing first." :
    "There's just one more step. Could you give me a moment to finish?");
  assert.equal(await evaluate('document.querySelector("[data-dictation-consent]").checked'),false);
  await click(".speech-disclosure summary");
  assert.equal(await evaluate('document.querySelector("#speech-engine").value'),"model");
  await click('[data-synthetic-speech-control="text-only"]');
  await click('[data-synthetic-speech-action="play"]');
  await until('document.querySelector("[data-synthetic-speech-status]").textContent.includes("finished")',
    "real synthesized reply", 150);
  const audio = await evaluate('({ended:window.voiceQA.ended, pcm:window.voiceQA.pcm, spoken:window.voiceQA.spoken, violations:window.voiceQA.violations, count:1+JSON.parse(document.querySelector("#care4-local-synthetic-speech-plan").textContent).chunks.length})');
  assert.equal(audio.ended, audio.count);
  assert.equal(audio.spoken.length,audio.count);
  assert.ok(audio.spoken.every(Boolean) && audio.pcm.every(Boolean));
  assert.equal(audio.violations,0);
  assert.deepEqual(failures,[]);
  assert.ok(assets.has("/local-asr/ready 204") && assets.has("/local-asr/worker.js 200") && assets.has("/local-voice/worker.js 200"));
  console.log("PASS",input.virtual ? "Web Audio virtual microphone" : "Chrome native file microphone","turn",input.index+1,"recognized and explicitly saved",input.action,
    "and played",audio.ended,"non-silent authorized speech segments; zero external requests.");
}
exercise().catch(async error => {
  console.error("FAIL",error.message);
  if (tab) {
    const state = await evaluate('({page:document.title,paused:!!document.querySelector("button[value=resume]"),context:window.voiceQA.contexts.map(c=>c.state), clips:window.voiceQA.clips, violations:window.voiceQA.violations, dictation:document.querySelector("[data-dictation-status]")?.textContent, speech:document.querySelector("[data-synthetic-speech-status]")?.textContent})').catch(()=>null);
    console.error("UI state",state,"local assets", [...assets].sort());
  }
  process.exitCode=1;
}).finally(async () => {
  await rpc("Browser.close").catch(()=>{});
  await Promise.race([exited,wait(2000)]);
  if (chrome.exitCode===null) chrome.kill();
});
