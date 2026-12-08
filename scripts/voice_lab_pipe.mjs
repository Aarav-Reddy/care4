// One local Care4 practice session. Only stdin and stdout carry user data.
import { createVoiceLabModel, ENROLLMENT_PROMPTS, validatePracticeText } from "./voice_lab_model.mjs";

const sessionType = process.argv[2];
if (!["analysis", "synthesis", "both", "extended-synthesis", "extended-both", "compare-synthesis", "compare-both",
  "trial-compare-synthesis", "trial-compare-both"].includes(sessionType)) process.exit(2);
const trial = sessionType.startsWith("trial-compare-");
if (trial && process.env.CARE4_VOICE_MODEL_TRIAL !== "1") process.exit(2);
const compare = trial || sessionType.startsWith("compare-");
const extended = compare || sessionType.startsWith("extended-");
const purpose = sessionType.split("-").at(-1);
const choices = {analysis: purpose !== "synthesis", synthesis: purpose !== "analysis"};
const prompts = extended ? {...ENROLLMENT_PROMPTS, ...(await import("./voice_enrollment.mjs")).EXTRA_ENROLLMENT_PROMPTS} : ENROLLMENT_PROMPTS;
const ids = Object.keys(prompts);
const readings = [];
let model;
let profile;
let standardProfile;
let phase = "new";
const maxPcm = 6 * 16000 * 4;
const decoder = new TextDecoder("utf-8", {fatal: true});

async function reply(kind, payload) {
  const bytes = typeof payload === "string" ? Buffer.from(payload) : payload;
  const header = Buffer.alloc(5);
  header.write(kind, 0, 1, "ascii");
  header.writeUInt32BE(bytes.length, 1);
  process.stdout.write(header);
  await new Promise((resolve, reject) => {
    process.stdout.write(bytes, err => err ? reject(err) : resolve());
  });
}

function nextReading() {
  const index = readings.length;
  return JSON.stringify({prompt: prompts[ids[index]], reading: index + 1, total: ids.length});
}

function referenceResult(reference) {
  if (!reference || !["match", "uncertain", "unavailable"].includes(reference.status) ||
      !Number.isInteger(reference.readings) || reference.readings < 0 || reference.readings > 2 ||
      typeof reference.reason !== "string" || reference.reason.length > 400 ||
      (reference.status === "match" && (typeof reference.label !== "string" || !reference.label.trim() || reference.label.length > 96))) {
    return {status: "unavailable", readings: 0, reason: "Care4 did not return a reference comparison."};
  }
  return {status: reference.status, readings: reference.readings, reason: reference.reason,
    ...(reference.status === "match" ? {label: reference.label} : {})};
}

async function handle(op, body) {
  if (op === "B" && phase === "new" && !body.length) {
    phase = "recording";
    return reply("J", nextReading());
  }
  if (op === "R" && phase === "recording" && body.length >= 7680 && body.length % 4 === 0) {
    const samples = new Float32Array(body.length / 4);
    for (let i = 0; i < samples.length; i++) samples[i] = body.readFloatLE(i * 4);
    body.fill(0);
    if (!samples.every(v => Number.isFinite(v) && Math.abs(v) <= 1)) {
      samples.fill(0);
      return reply("E", "");
    }
    readings.push({promptId: ids[readings.length], samples, sampleRate: 16000});
    if (readings.length < ids.length) return reply("J", nextReading());
    phase = "complete";
    try {
      model = await createVoiceLabModel(trial ? {inverseCalibration:true} : {});
      const result = compare ? await model.fitComparison(readings, choices) : await model.fitReadings(readings, choices);
      profile = result.profile;
      standardProfile = result.standardProfile;
      for (const reading of readings) reading.samples.fill(0);
      readings.length = 0;
      // Return only feedback fields. Speaker representations and fitted parameters stay in this worker.
      const analysis = choices.analysis && result.analysis ? {
        reason: result.analysis.reason,
        reference: referenceResult(result.analysis.reference),
        features: result.analysis.features.map(({id, label, decision, words}) => ({
          id, label, decision, words: words.map(({word, decision: reading, alignment}) => ({word, decision: reading, alignment})),
        })),
      } : null;
      const feedback = {analysis, canPlay: Boolean(profile && choices.synthesis)};
      if (extended) {
        const {submitted, used, verified} = result.enrollment ?? {};
        if (submitted !== ids.length || !Number.isInteger(used) || !Number.isInteger(verified) ||
            used < 0 || used > verified || verified > submitted ||
            (feedback.canPlay ? used < 3 : used !== 0)) throw new Error("Inconsistent enrollment counters");
        feedback.enrollment = {submitted, used, verified};
      }
      if (compare) {
        feedback.comparison = {two: Boolean(standardProfile), six: Boolean(profile)};
        if (trial) feedback.comparison.experimentalSix = true;
        feedback.canPlay = Boolean(standardProfile || profile);
      }
      await reply("J", JSON.stringify(feedback));
    } finally {
      for (const reading of readings) reading.samples.fill(0);
      readings.length = 0;
    }
    return;
  }
  if (phase === "complete" && choices.synthesis && body.length <= 480 &&
      ((op === "P" && !compare && profile) || (op === "C" && compare && (standardProfile || profile)))) {
    let text;
    try { text = validatePracticeText(decoder.decode(body)); } catch { return reply("E", ""); }
    const clips = [];
    let packet;
    try {
      for (const selected of compare ? [standardProfile, profile] : [profile]) {
        const options = trial && selected === profile ? {wordRepair:true} : {};
        const audio = selected ? await model.synthesizeText(selected, text, options) : null;
        clips.push(audio);
        if (audio && (audio.sampleRate !== 24000 || !(audio.samples instanceof Float32Array) || !audio.samples.length ||
            audio.samples.length > 30 * 24000 || !audio.samples.every(n => Number.isFinite(n) && Math.abs(n) <= 1))) {
          throw new Error("Unexpected synthesis output");
        }
      }
      const data = clips.map(a => a ? Buffer.from(a.samples.buffer, a.samples.byteOffset, a.samples.byteLength) : Buffer.alloc(0));
      if (!compare) return await reply("A", data[0]);
      const sizes = Buffer.alloc(8);
      sizes.writeUInt32BE(data[0].length);
      sizes.writeUInt32BE(data[1].length, 4);
      packet = Buffer.concat([sizes, ...data]);
      await reply("C", packet);
    } finally {
      packet?.fill(0);
      for (const audio of clips) audio?.samples.fill(0);
    }
    return;
  }
  return reply("E", "");
}

async function run() {
  let pending = Buffer.alloc(0);
  for await (const part of process.stdin) {
    const joined = Buffer.concat([pending, part]);
    part.fill(0);
    pending.fill(0);
    pending = joined;
    if (pending.length < 5) continue;
    const size = pending.readUInt32BE(1);
    if (size > maxPcm || pending.length > 5 + size) throw new Error("Invalid local frame");
    if (pending.length !== 5 + size) continue;
    try { await handle(String.fromCharCode(pending[0]), pending.subarray(5)); }
    finally { pending.fill(0); pending = Buffer.alloc(0); }
  }
}

try { await run(); }
catch { process.exitCode = 1; }
finally {
  for (const reading of readings) reading.samples.fill(0);
  if (profile) model?.revoke(profile);
  if (standardProfile) model?.revoke(standardProfile);
  await model?.close();
}
