// Frozen synthetic follow-up with at most three alternates per sentence.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {loadPcm, readJson, saveJson, saveRendered, specification, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {analyzeWords} from "./benchmark_voice_browser_trial.mjs";
import {renderQwenTakes} from "./benchmark_voice_qwen_trial.mjs";
import {repairChoice} from "./benchmark_qwen_word_repair.mjs";

const protocolBytes = await readFile(new URL("../docs/research/voice-qwen-bounded-repair-protocol.json", import.meta.url));
const protocol = JSON.parse(protocolBytes);
const boundedRepairProtocolSha256 = createHash("sha256").update(protocolBytes).digest("hex");
const panel = "preference";
const spec = specification(panel);
const sourceArms = {repairtwo:"qwentwo", repairsix:"qwen"};

export function rankCandidates(first, candidates) {
  let index = -1, fewestErrors = first.errors;
  const reasons = candidates.map(({transcript}, candidate) => {
    if (fewestErrors === 0) return "unused-after-exact";
    const reason = repairChoice(first, transcript);
    if (reason !== "fewer-word-errors") return reason;
    if (transcript.errors >= fewestErrors) return "no-better-than-earlier-candidate";
    index = candidate;
    fewestErrors = transcript.errors;
    return reason;
  });
  return {index, reasons, errors:fewestErrors};
}

async function verifyOutput(dir, output) {
  (await loadPcm(dir, output.high)).samples.fill(0);
  (await loadPcm(dir, output.low)).samples.fill(0);
}

async function generate(dir, data, arm, row, options) {
  const takes = [], renders = [];
  const {speaker, text, originalSeed} = row;
  const next = protocol.additionalRetries.map(({offset, suffix}) => ({seed:originalSeed + offset, suffix}));
  try {
    for (const clip of data.clips.filter(clip => clip.speaker === speaker)) {
      takes.push({promptId:clip.promptId, ...await loadPcm(dir, clip)});
    }
    renders.push(...renderQwenTakes(takes, next.map(() => spec.sentences[text].text),
      next.map(candidate => candidate.seed), true, sourceArms[arm]));
    const outputs = [];
    for (const [i, render] of renders.entries()) {
      const label = protocol.arms[arm] + next[i].suffix;
      outputs.push(await saveRendered(dir, panel, label, speaker, text, render, options));
    }
    const transcripts = await analyzeWords(dir, outputs, spec, {allowUnavailable:true});
    return next.map(({seed}, i) => ({seed, output:outputs[i], transcript:transcripts[i]}));
  } finally {
    for (const audio of [...takes, ...renders]) audio.samples.fill(0);
  }
}

async function run(id, resume) {
  assert.equal(protocol.panel, panel);
  assert.equal(protocol.casesPerArm, spec.speakers.length * spec.sentences.length);
  assert.deepEqual(Object.keys(protocol.arms), Object.keys(sourceArms));
  const dir = await trialDir(id);
  const get = name => readJson(dir, name, protocol.inputSha256[name]);
  const data = await get("preference-stimuli.json");
  const earlier = await get("word-repair-decisions.json");
  assert.equal(data.protocolSha256, studyHash(panel));
  assert.equal(earlier.repairProtocolSha256, protocol.repairProtocolSha256);
  const batches = {};
  const decisions = {boundedRepairProtocolSha256, arms:{}};
  const pending = [];
  for (const [arm, boundedArm] of Object.entries(protocol.arms)) {
    const batch = await get("preference-" + arm + "-full.json");
    assert.equal(batch.arm, arm);
    assert.equal(batch.repairProtocolSha256, protocol.repairProtocolSha256);
    assert.equal(batch.outputs.length, protocol.casesPerArm);
    const earlierRows = earlier.arms[arm];
    assert.equal(earlierRows.length, protocol.casesPerArm);
    const rows = [];
    for (const [i, row] of earlierRows.entries()) {
      const {speaker, text, original, first, originalSeed, alternate, alternateSeed, retry, selected} = row;
      assert.equal(speaker * spec.sentences.length + text, i);
      assert.deepEqual(row[selected], batch.outputs[i]);
      await verifyOutput(dir, original);
      assert.equal(Boolean(alternate), first.errors > 0);
      const candidates = [];
      if (alternate) {
        await verifyOutput(dir, alternate);
        candidates.push({seed:alternateSeed, output:alternate, transcript:retry});
      }
      const initial = rankCandidates(first, candidates);
      assert.equal(initial.index === -1 ? "original" : "alternate", selected);
      const entry = {speaker, text, original, first, originalSeed, candidates};
      if (initial.errors > 0) pending.push({arm, entry});
      rows.push(entry);
    }
    batches[arm] = batch;
    decisions.arms[boundedArm] = rows;
  }
  const attempts = pending.map(({arm, entry:{speaker,text,originalSeed}}) => ({
    arm:protocol.arms[arm], speaker, text, seeds:protocol.additionalRetries.map(({offset}) => originalSeed + offset),
  }));
  const receipt = {boundedRepairProtocolSha256, attempts};
  const options = {verifyExisting:resume};
  if (resume) assert.deepEqual(await readJson(dir, "bounded-word-attempt.json"), receipt, "Bounded repair receipt changed");
  else await saveJson(dir, "bounded-word-attempt.json", receipt);
  for (const {arm, entry} of pending) entry.candidates.push(...await generate(dir, data, arm, entry, options));
  for (const [arm, boundedArm] of Object.entries(protocol.arms)) {
    const rows = decisions.arms[boundedArm];
    for (const row of rows) {
      const {index, reasons} = rankCandidates(row.first, row.candidates);
      for (const [i, candidate] of row.candidates.entries()) candidate.reason = reasons[i];
      const choice = row.candidates[index];
      row.selected = choice?.output ?? row.original;
      row.selectedSeed = choice?.seed ?? row.originalSeed;
    }
    await saveJson(dir, "preference-" + boundedArm + "-full.json", {
      ...batches[arm], arm:boundedArm, boundedRepairProtocolSha256, outputs:rows.map(row => row.selected),
    }, options);
  }
  await saveJson(dir, "bounded-word-decisions.json", decisions, options);
  for (const [arm, rows] of Object.entries(decisions.arms)) {
    const extra = rows.flatMap(row => row.candidates.slice(1));
    const considered = extra.filter(attempt => attempt.reason !== "unused-after-exact").length;
    const changed = rows.filter(row => row.selectedSeed !== row.originalSeed).length;
    console.log(arm + ": " + rows.length + " cases, " + extra.length + " new candidates, " + considered + " considered, " + changed + " alternates selected");
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const [id, flag, ...extra] = process.argv.slice(2);
  assert.ok(extra.length === 0 && (flag === undefined || flag === "--resume"));
  run(id, flag === "--resume").catch(error => {console.error(error.message); process.exitCode = 1;});
}
