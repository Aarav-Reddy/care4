// Only fixed public generators supply speech. This CLI accepts no recording or speaker identifier.
import assert from "node:assert/strict";
import {execFile} from "node:child_process";
import {createHash} from "node:crypto";
import {mkdir, mkdtemp, realpath, writeFile} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath, pathToFileURL} from "node:url";
import {createHeldOutKittenFixture} from "./benchmark_voice_accent.mjs";
import {createKokoroFixture} from "./benchmark_voice_transfer.mjs";
import {createVoiceLabModel, ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {EXTRA_ENROLLMENT_PROMPTS} from "./voice_enrollment.mjs";
import {basePracticePhones} from "./voice_lab_text.mjs";
import {describe, distances, resample, wordErrors} from "./benchmark_voice_lab.mjs";
import smoke from "./voice_smoke_worker.js";

const enroll = {...ENROLLMENT_PROMPTS, ...EXTRA_ENROLLMENT_PROMPTS};
export const enrollmentPhones = {
  soundcheck:"ðə lˈɑːst tˈɑːsk nˈidz mˈɔː kˈɛə.",
  soundcheck2:"plˈiz ˈɑːsk fɔː mˈɔː tˈIm ˈɑːftə klˈɑːs.",
  detail1:"sʌm wˈɔːm sˈup ɪz ɹˈɛdi nˈW.",
  detail2:"kʊd ju klˈQz ðə kˈɪtʃən wˈɪndQ?",
  detail3:"mI ʃˈuz fˈil ɡˈʊd tədˈA.",
  detail4:"wi kæn lˈɪsən tə kwˈIət mjˈuzɪk.",
};
const heldOut = [
  ["Leave the green coat on the chair.", "lˈiv ðə ɡɹˈin kˈQt ɒn ðə tʃˈɛə."],
  ["I would like to rest before lunch.", "I wʊd lˈIk tə ɹˈɛst bɪfˈɔː lˈʌntʃ."],
  ["Do not move my red bag.", "du nˈɒt mˈuv mI ɹˈɛd bˈæɡ."],
  ["Can you bring the phone upstairs?", "kæn ju bɹˈɪŋ ðə fˈQn ʌpstˈɛəz?"],
];
const names = ["Kokoro Isabella", "Kitten mixture 0.81 at minus three semitones", "Kitten expr-voice-3-m"];
export const evaluationModels = {
  accentProxy:{model:"Jzuluaga/accent-id-commonaccent_ecapa", revision:"14bebf44b7e7a34204d0acc2c897935945fb5c51",
    checkpointSha256:"7ffa5ac9c0ec21fd6677fa8a39b3b045f182236f5c312a8edca385dfa79e7e3c", purpose:"Accent reference groups"},
  speakerVerification:{model:"speechbrain/spkrec-ecapa-voxceleb", revision:"0f99f2d0ebe89ac095bcc5903c4dd8f72b367286",
    checkpointSha256:"0575cb64845e6b9a10db9bcb74d5ac32b326b8dc90352671d345e2ee3d0126a2", purpose:"Speaker verification"},
};
const root = fileURLToPath(new URL("../", import.meta.url));
const copy = a => ({samples:a.samples.slice(), sampleRate:a.sampleRate});
const key = (kind, speaker, sentence) => [kind, speaker, sentence].join("/");
const mean = values => values.length ? values.reduce((n,v) => n + v, 0) / values.length : null;

export function packMetricInputs(clips) {
  assert.ok(clips.length > 0 && clips.length <= 64);
  const count = Buffer.alloc(4);
  count.writeUInt32LE(clips.length);
  const chunks = [count];
  for (const {pcm} of clips) {
    assert.ok(pcm instanceof Float32Array && pcm.length >= 4000 && pcm.length <= 240000);
    assert.ok(pcm.every(v => Number.isFinite(v) && Math.abs(v) <= 1));
    const frame = Buffer.alloc(4 + pcm.length * 4);
    frame.writeUInt32LE(pcm.length);
    for (let i = 0; i < pcm.length; i++) frame.writeFloatLE(pcm[i], 4 + i * 4);
    chunks.push(frame);
  }
  const result = Buffer.concat(chunks);
  for (const chunk of chunks) chunk.fill(0);
  return result;
}

async function similarities(payload, n, speakerMetric) {
  const python = path.join(root, ".care4/voice-models/reference-runtime/bin/python");
  const script = path.join(root, "scripts/benchmark_voice_embedding.py");
  const matrix = await new Promise((resolve, reject) => {
    const mode = speakerMetric ? "--synthetic-speaker-verification" : "--synthetic-benchmark";
    const child = execFile(python, ["-I", "-B", script, mode], {
      encoding:"buffer", maxBuffer:65536, timeout:240000, killSignal:"SIGKILL",
      env:{OMP_NUM_THREADS:"2",OPENBLAS_NUM_THREADS:"1",HF_HUB_OFFLINE:"1",HF_HUB_DISABLE_TELEMETRY:"1"},
    }, (err, stdout) => { if (err) reject(new Error("Frozen similarity scorer failed")); else resolve(stdout); });
    child.stdin.on("error", reject);
    child.stdin.end(payload);
  });
  assert.equal(matrix.length, 4 * n * n);
  const scores = Array.from({length:n}, (_, i) => Array.from({length:n}, (_, j) => matrix.readFloatLE(4 * (n * i + j))));
  for (let i = 0; i < n; i++) {
    assert.ok(Math.abs(scores[i][i] - 1) < 1e-4);
    for (let j = 0; j < n; j++) assert.ok(Number.isFinite(scores[i][j]) && Math.abs(scores[i][j] - scores[j][i]) < 1e-4);
  }
  return scores;
}

export function scoreSimilarities(index, scores, methods = ["two", "six"]) {
  const [beforeMethod, afterMethod] = methods;
  const changeKey = beforeMethod === "two" ? "pairedChangeFromTwoToSix" : "pairedChange";
  const positions = new Map(index.map((k, i) => [k, i]));
  function score(a, b) {
    const i = positions.get(a), j = positions.get(b);
    return i === undefined || j === undefined ? null : scores[i][j];
  }
  const natural = [];
  for (let speaker = 0; speaker < names.length; speaker++) {
    for (let text = 0; text < heldOut.length; text++) {
      // Different text, same ideal recording conditions. Compare to both wrong public voices.
      const source = key("reference",speaker,text);
      for (let other = 0; other < heldOut.length; other++) {
        if (other === text) continue;
        const byVoice = names.map((_, i) => score(source,key("reference",i,other)));
        natural.push({own:byVoice[speaker], others:byVoice.filter((_,i) => i !== speaker)});
      }
    }
  }
  const recognition = {
    trials:natural.length, correct:natural.filter(x => x.own > Math.max(...x.others)).length,
    meanSameVoiceDifferentText:mean(natural.map(x => x.own)), meanWrongVoiceDifferentText:mean(natural.flatMap(x => x.others)),
  };
  const summary = {}, cases = [];
  for (const kind of ["stock", ...methods]) {
    const rows = [];
    for (const [speaker] of names.entries()) for (const [text] of heldOut.entries()) {
      const ref = key("reference",speaker,text);
      const own = score(ref,key(kind,kind === "stock" ? -1 : speaker,text));
      const wrong = kind === "stock" ? [] : names.flatMap((_, i) => {
        if (i === speaker) return [];
        const val = score(ref,key(kind,i,text));
        return val === null ? [] : [{speaker:i, cosine:val}];
      });
      const row = {kind,speaker,text,matched:own,wrong};
      cases.push(row);
      if (own !== null) rows.push(row);
    }
    const complete = rows.filter(r => r.wrong.length === names.length - 1);
    const pairs = rows.flatMap(r => r.wrong.map(w => [r.matched,w.cosine]));
    summary[kind] = {completed:rows.length,planned:names.length*heldOut.length,
      meanMatched:mean(rows.map(r => r.matched)), meanWrong:mean(pairs.map(pair => pair[1])),
      matchedBeatsWrong:pairs.filter(([yes,no]) => yes > no).length, pairComparisons:pairs.length,
      rankedFirst:complete.filter(r => r.matched > Math.max(...r.wrong.map(w => w.cosine))).length,
      threeWayComparisons:complete.length};
  }
  const change = [];
  for (const [speaker] of names.entries()) for (const [text] of heldOut.entries()) {
    const ref = key("reference",speaker,text), a = score(ref,key(beforeMethod,speaker,text)), b = score(ref,key(afterMethod,speaker,text));
    if (a !== null && b !== null) change.push(b-a);
  }
  const crossText = {summary:{}, cases:[]};
  for (const kind of ["stock", ...methods]) {
    const scored = [];
    for (const [speaker] of names.entries()) for (const [text] of heldOut.entries()) {
      const clone = key(kind,kind === "stock" ? -1 : speaker,text);
      if (!positions.has(clone)) continue;
      const byVoice = names.map((_,candidate) => mean(heldOut.flatMap((__,candidateText) =>
        candidateText === text ? [] : [score(clone,key("reference",candidate,candidateText))])));
      const competitors = byVoice.filter((_,i) => i !== speaker);
      const row = {kind,speaker,text,matched:byVoice[speaker],wrong:competitors,
        margin:byVoice[speaker]-Math.max(...competitors)};
      scored.push(row);
      crossText.cases.push(row);
    }
    crossText.summary[kind] = {trials:scored.length,planned:names.length*heldOut.length,
      rankedFirst:scored.filter(r => r.margin > 0).length, meanMatched:mean(scored.map(r => r.matched)),
      meanWrong:mean(scored.flatMap(r => r.wrong)), meanMargin:mean(scored.map(r => r.margin))};
  }
  const pairedCross = crossText.cases.filter(r => r.kind === afterMethod).flatMap(r => {
    const before = crossText.cases.find(a => a.kind === beforeMethod && a.speaker === r.speaker && a.text === r.text);
    return before ? [r.margin-before.margin] : [];
  });
  crossText[changeKey] = {trials:pairedCross.length, improvedMargin:pairedCross.filter(d => d > 0).length,
    meanMarginGain:mean(pairedCross)};
  return {referenceControl:recognition, summary,
    [changeKey]:{clips:change.length, improved:change.filter(d => d > 0).length, meanCosineGain:mean(change)}, cases,
    crossText};
}

export async function scoreFrozenClips(payload, index, speakerVerification, methods) {
  assert.ok(Buffer.isBuffer(payload) && index.length === payload.readUInt32LE(0));
  assert.ok(index.length >= 16 && index.length <= 40 && index.length % 4 === 0);
  return scoreSimilarities(index, await similarities(payload, index.length, speakerVerification), methods);
}

export async function syntheticSpeakerMatrix(clips) {
  assert.ok(clips.length >= 16 && clips.length <= 40 && clips.length % 4 === 0);
  const payload = packMetricInputs(clips);
  try { return await similarities(payload, clips.length, true); }
  finally { payload.fill(0); }
}

export function pairedAcousticChange(rows) {
  const paired = rows.filter(r => r.kind === "six").flatMap(after => {
    const before = rows.find(r => r.kind === "two" && r.speaker === after.speaker && r.text === after.text);
    return before ? [[before,after]] : [];
  });
  const measures = {};
  for (const field of ["envelopeDb","pitchSemitones","contourSemitones","durationMs"]) {
    const deltas = paired.flatMap(([a,b]) => Number.isFinite(a[field]) && Number.isFinite(b[field]) ? [b[field]-a[field]] : []);
    measures[field] = {pairs:deltas.length,lowerError:deltas.filter(d => d < 0).length,
      sameError:deltas.filter(d => d === 0).length,meanErrorChange:mean(deltas)};
  }
  return {pairs:paired.length,measures,twoWordErrors:paired.reduce((n,[r]) => n+r.asr.errors,0),
    sixWordErrors:paired.reduce((n,[,r]) => n+r.asr.errors,0),words:paired.reduce((n,[r]) => n+r.asr.words,0)};
}

async function saveListening(clips) {
  assert.equal(await realpath(path.join(root,".care4")),path.join(root,".care4"));
  const dir = path.join(root, ".care4/voice-evaluation");
  await mkdir(dir,{mode:0o700,recursive:true});
  assert.equal(await realpath(dir),dir);
  const target = await mkdtemp(path.join(dir,"six-reading-"));
  const total = clips.reduce((sum,c) => sum+c.samples.length,0) + 2*14400;
  const wav = Buffer.alloc(44 + 2*total);
  wav.write("RIFF",0); wav.writeUInt32LE(wav.length-8,4); wav.write("WAVEfmt ",8); wav.writeUInt32LE(16,16);
  wav.writeUInt16LE(1,20); wav.writeUInt16LE(1,22); wav.writeUInt32LE(24000,24); wav.writeUInt32LE(48000,28);
  wav.writeUInt16LE(2,32); wav.writeUInt16LE(16,34); wav.write("data",36); wav.writeUInt32LE(2*total,40);
  let offset = 44;
  for (const [i,clip] of clips.entries()) {
    assert.equal(clip.sampleRate,24000);
    for (const v of clip.samples) { wav.writeInt16LE(Math.round(32767*Math.max(-1,Math.min(1,v))),offset); offset += 2; }
    if (i !== clips.length-1) offset += 28800;
  }
  const filename = path.join(target,"reference-two-six.wav");
  await writeFile(filename,wav,{flag:"wx",mode:0o600});
  wav.fill(0);
  return path.relative(root,filename);
}

async function main() {
  const options = new Set(process.argv.slice(2));
  assert.ok([...options].every(o => ["--listening-example","--speaker-metric","--keep-synthetic-frames","--browser-input","--word-repair"].includes(o)));
  const browserCapture = options.has("--browser-input")
    ? (await import("./benchmark_voice_capture.mjs")).capturePublicFixture : null;
  const reviewWords = options.has("--word-repair");
  const renderTimes = [];
  assert.deepEqual(Object.keys(enroll),Object.keys(enrollmentPhones));
  const rows = [], records = new Map(), order = [], enrollments = [];
  const sourceModel = await createVoiceLabModel({neuralTone:false,referenceClassifier:false});
  const kokoro = await createKokoroFixture();
  const unused = await createHeldOutKittenFixture();
  let listening = null, savedInputs = null;
  const controls = {mix:0.81,pitchSemitones:-3};
  async function source(voice,text,phones) {
    let a;
    if (voice === 0) a = await kokoro.render(phones);
    else if (voice === 1) a = await sourceModel.renderPublicText(text,controls);
    else a = await unused(text,"PLAIN.STANDARD.CLEAR",null,0.8,basePracticePhones);
    const peak = a.samples.reduce((h,x) => Math.max(h,Math.abs(x)),0);
    assert.ok(peak > 0);
    for (let i = 0; i < a.samples.length; i++) a.samples[i] *= 0.9/peak;
    return a;
  }
  function capture(kind, speaker, text, audio) {
    const name = key(kind,speaker,text);
    const pcm = resample(copy(audio));
    const record = {name,kind,speaker,text,pcm,metrics:describe(pcm)};
    records.set(name,record);
    order.push(record);
  }
  try {
    for (let text = 0; text < heldOut.length; text++) {
      const audio = await sourceModel.renderPublicText(heldOut[text][0],{mix:0});
      try { capture("stock",-1,text,audio); } finally { audio.samples.fill(0); }
    }
    for (const [speaker, name] of names.entries()) {
      const readings = [], listen = [];
      try {
        for (const [id,text] of Object.entries(enroll)) {
          const audio = await source(speaker,text,enrollmentPhones[id]);
          if (browserCapture) {
            try {
              assert.equal(audio.sampleRate, 24000);
              readings.push({promptId:id, samples:browserCapture(audio, 48000), sampleRate:16000});
            } finally { audio.samples.fill(0); }
          } else {
            readings.push({promptId:id, ...audio});
          }
        }
        for (const [i,[text,phones]] of heldOut.entries()) {
          const audio = await source(speaker,text,phones);
          try { capture("reference",speaker,i,audio); if (options.has("--listening-example") && !listening && i === 0) listen.push(copy(audio)); }
          finally { audio.samples.fill(0); }
        }
        for (const [kind,n] of [["two",2],["six",6]]) {
          const model = await createVoiceLabModel({referenceClassifier:false});
          let profile;
          try {
            const subset = readings.slice(0,n).map(a => ({promptId:a.promptId,...copy(a)}));
            let fit;
            try { fit = await model.fitReadings(subset,{analysis:false,synthesis:true}); }
            finally { for (const a of subset) a.samples.fill(0); }
            profile = fit.profile;
            enrollments.push({speaker,kind,accepted:Boolean(profile),details:fit.enrollment ?? null});
            if (!profile) continue;
            for (const [i,[text]] of heldOut.entries()) {
              const start = performance.now();
              const a = await model.synthesizeText(profile,text, reviewWords && kind === "six" ? {wordRepair:true} : {});
              if (reviewWords) renderTimes.push({kind,speaker,text:i,ms:Math.round(performance.now()-start)});
              try { capture(kind,speaker,i,a); if (options.has("--listening-example") && !listening && i === 0) listen.push(copy(a)); }
              finally { a.samples.fill(0); }
            }
          } finally { if (profile) model.revoke(profile); await model.close(); }
          process.stderr.write("Evaluated " + name + " with " + n + " enrollment readings.\n");
        }
        if (!listening && listen.length === 3) listening = {speaker:name,sentence:heldOut[0][0],order:["reference","two","six"],path:await saveListening(listen)};
      } finally { for (const a of [...readings,...listen]) a.samples.fill(0); }
    }
    const payload = packMetricInputs(order);
    const index = order.map(r => r.name);
    let proxy, speakerVerification = null;
    try {
      if (options.has("--keep-synthetic-frames")) {
        const parent = path.join(root,".care4/tmp");
        assert.equal(await realpath(parent),parent);
        const folder = await mkdtemp(path.join(parent,"enrollment-public-metrics-"));
        const bundle = path.join(folder,"frames.bin");
        await writeFile(bundle,payload,{flag:"wx",mode:0o600});
        process.stderr.write("Synthetic metric input: " + path.relative(root,bundle) + "\n");
        savedInputs = {bytes:payload.length,sha256:createHash("sha256").update(payload).digest("hex")};
      }
      proxy = await scoreFrozenClips(payload,index,false);
      if (options.has("--speaker-metric")) speakerVerification = await scoreFrozenClips(payload,index,true);
    } finally { payload.fill(0); }
    const files = ["model-1.bin","model-2.bin","model-3.bin"].map(part =>
      [part,path.join(smoke.assets,"wav2vec2-base-960h","q4-"+part)]);
    await smoke.withWorker("asr-worker.js",files,async send => {
      for (const record of order) {
        const reply = await send({samples:record.pcm.slice(),sampleRate:16000});
        record.asr = wordErrors(heldOut[record.text][0],reply?.text || "");
        if (reviewWords) record.asr.heard = reply?.text || "";
      }
    });
    const measures = ["envelopeDb","pitchSemitones","contourSemitones","durationMs"], summary = {};
    for (const kind of ["reference","stock","two","six"]) {
      for (const [speaker] of names.entries()) for (const [text] of heldOut.entries()) {
        const reference = records.get(key("reference",speaker,text));
        const a = records.get(key(kind,kind === "stock" ? -1 : speaker,text));
        if (a) rows.push({kind,speaker,text,...distances(reference.metrics,a.metrics),asr:a.asr});
      }
      const accepted = rows.filter(r => r.kind === kind);
      summary[kind] = Object.fromEntries(measures.map(k => [k,mean(accepted.map(r => r[k]).filter(Number.isFinite))]));
      const distinct = kind === "stock" ? accepted.filter(r => r.speaker === 0) : accepted;
      Object.assign(summary[kind],{comparisons:accepted.length,distinctUtterances:distinct.length,
        wordErrors:distinct.reduce((n,r)=>n+r.asr.errors,0),words:distinct.reduce((n,r)=>n+r.asr.words,0)});
    }
    console.log(JSON.stringify({design:"Synthetic, three public voices, four held-out texts, two and six input readings.",
      ...(reviewWords ? {wordRepairReview:{mode:"Extended only. Up to one slower rendition with the enrolled speaker.",
        measurement:"The selection and evaluation use the same Wav2Vec2 weights and distinct rate converters.",
        syntheticOutputTimes:renderTimes}} : {}),
      ...(browserCapture ? {enrollmentInput:{source:"Public synthetic voices", sourceRateHz:24000,
        nativeRateHz:48000, fitRateHz:16000, channels:1, nativeBlockFrames:128,
        processing:"Linear interpolation to the native rate, then the production Care4 capture worklet. Enrollment only.",
        productionWorklet:"static/js/candidate-pcm-worklet.js", purposes:{analysis:false,synthesis:true}}} : {}),
      speakers:names,sentences:heldOut.map(([text])=>text),enrollmentPrompts:enroll,enrollments,clipOrder:index,
      plannedSentencesPerMode:names.length*heldOut.length,measurement:"Higher cosine is closer. Lower acoustic error is closer.",
      proxyDescription:"Frozen CommonAccent ECAPA accent representation. It was trained for accent groups and cannot validate speaker identity.",
      evaluationModels,independentAccentProxy:proxy,independentSpeakerVerification:speakerVerification,
      acousticAndWordErrors:summary,pairedAcousticChange:pairedAcousticChange(rows),rows,listening,syntheticMetricInput:savedInputs},null,2));
  } finally {
    for (const r of records.values()) r.pcm.fill(0);
    await sourceModel.close();
    await kokoro.close();
    await unused.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(err => { console.error("Enrollment benchmark failed.",err.message); process.exitCode = 1; });
}
