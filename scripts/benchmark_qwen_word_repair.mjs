// Compare a single local word-repair retry on the frozen synthetic Qwen panel.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {isDeepStrictEqual} from "node:util";
import {loadPcm, readJson, root, saveJson, saveRendered, specification, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {analyzeWords} from "./benchmark_voice_browser_trial.mjs";
import {renderQwenTakes} from "./benchmark_voice_qwen_trial.mjs";

const protocolBytes = await readFile(new URL("../docs/research/voice-qwen-repair-protocol.json", import.meta.url));
const protocol = JSON.parse(protocolBytes);
const repairProtocolSha256 = createHash("sha256").update(protocolBytes).digest("hex");
const panel = "preference";
const spec = specification(panel);
const sourceArms = {ctxtwo:"qwentwo", ctxsix:"qwen"};

export function repairChoice(first, retry) {
  if (first.errors === 0) return "exact-original";
  if (!retry) return "no-usable-retry-transcript";
  if (retry.errors >= first.errors) return "retry-has-no-fewer-errors";
  if (retry.edits.some(edit => edit.type === "D" &&
      !first.edits.some(before => before.type === "D" && before.at === edit.at && before.expected === edit.expected))) {
    return "retry-adds-deletion";
  }
  if (retry.lostNegation) return "retry-loses-negation";
  if (retry.polarityEdits.some(edit => !first.polarityEdits.some(before => isDeepStrictEqual(before, edit)))) {
    return "retry-adds-polarity-edit";
  }
  return "fewer-word-errors";
}

async function renderAlternates(dir, data, arm, rows, options) {
  for (const [speaker] of spec.speakers.entries()) {
    const flagged = rows.filter(row => row.speaker === speaker && row.alternateSeed !== null);
    if (flagged.length === 0) continue;
    const takes = [], renders = [];
    try {
      for (const clip of data.clips.filter(row => row.speaker === speaker)) {
        takes.push({promptId:clip.promptId, ...await loadPcm(dir, clip)});
      }
      renders.push(...renderQwenTakes(takes, flagged.map(row => spec.sentences[row.text].text),
        flagged.map(row => row.alternateSeed), true, sourceArms[arm]));
      for (const render of renders) {
        const row = flagged[render.text];
        row.alternate = await saveRendered(dir, panel, protocol.arms[arm], speaker, row.text, render, options);
      }
    } finally {
      for (const audio of [...takes, ...renders]) audio.samples.fill(0);
    }
  }
}

async function run(id, resume) {
  assert.equal(protocol.panel, panel);
  assert.equal(protocol.casesPerArm, spec.speakers.length * spec.sentences.length);
  assert.deepEqual(Object.keys(protocol.arms), Object.keys(sourceArms));
  const dir = await trialDir(id);
  const get = name => readJson(dir, name, protocol.inputSha256[name]);
  const data = await get("preference-stimuli.json");
  const baseline = await readJson(path.join(root, "docs/research"), "voice-qwen-head-to-head-context.json", protocol.baselineReportSha256);
  assert.equal(data.protocolSha256, studyHash(panel));
  assert.equal(baseline.stage, "context");
  const batches = {};
  for (const arm of Object.keys(sourceArms)) {
    const batch = await get("preference-" + arm + "-full.json");
    assert.equal(batch.arm, arm);
    assert.equal(batch.protocolSha256, studyHash(panel));
    assert.deepEqual(batch.contextPairs, baseline.contextPairs[arm]);
    assert.equal(batch.outputs.length, protocol.casesPerArm);
    for (const [i, row] of batch.outputs.entries()) {
      assert.equal(row.speaker * spec.sentences.length + row.text, i);
      assert.equal(row.low.sha256, baseline.rows[arm][i].pcm16kSha256);
      (await loadPcm(dir, row.high)).samples.fill(0);
    }
    batches[arm] = batch;
  }
  const originals = Object.values(batches).flatMap(batch => batch.outputs);
  const scores = await analyzeWords(dir, originals, spec);
  let offset = 0;
  const decisions = {repairProtocolSha256, arms:{}};
  for (const [arm, batch] of Object.entries(batches)) {
    const firstScores = scores.slice(offset, offset + batch.outputs.length);
    offset += firstScores.length;
    assert.deepEqual(firstScores, baseline.rows[arm].map(row => row.wav2vec), "Original transcripts changed: " + arm);
    decisions.arms[protocol.arms[arm]] = batch.outputs.map((original, index) => {
      const {speaker, text} = original;
      const first = firstScores[index];
      const originalSeed = protocol.seed.base + protocol.seed.speakerStep * speaker + text;
      const alternateSeed = first.errors > 0 ? originalSeed + protocol.seed.retryOffset : null;
      return {speaker, text, original, alternate:null, first, retry:null, originalSeed, alternateSeed};
    });
  }
  const attempts = Object.entries(decisions.arms).flatMap(([arm, rows]) => rows
    .filter(row => row.alternateSeed !== null).map(({speaker,text,alternateSeed}) => ({arm,speaker,text,alternateSeed})));
  const receipt = {repairProtocolSha256, attempts};
  const options = {verifyExisting:resume};
  // An exclusive receipt prevents a second attempt on the same archived trial.
  if (resume) assert.deepEqual(await readJson(dir, "word-repair-attempt.json"), receipt, "Repair receipt changed");
  else await saveJson(dir, "word-repair-attempt.json", receipt);
  for (const [arm, repaired] of Object.entries(protocol.arms)) {
    const rows = decisions.arms[repaired];
    await renderAlternates(dir, data, arm, rows, options);
    const attempted = rows.filter(row => row.alternate);
    const retries = await analyzeWords(dir, attempted.map(row => row.alternate), spec, {allowUnavailable:true});
    for (const [i, row] of attempted.entries()) row.retry = retries[i];
    for (const row of rows) {
      row.reason = repairChoice(row.first, row.retry);
      row.selected = row.reason === "fewer-word-errors" ? "alternate" : "original";
    }
    await saveJson(dir, "preference-" + repaired + "-full.json", {
      ...batches[arm], arm:repaired, repairProtocolSha256, outputs:rows.map(row => row[row.selected]),
    }, options);
  }
  await saveJson(dir, "word-repair-decisions.json", decisions, options);
  for (const [arm, rows] of Object.entries(decisions.arms)) {
    const attempted = rows.filter(row => row.alternate).length;
    const selected = rows.filter(row => row.selected === "alternate").length;
    console.log(arm + ": " + rows.length + " cases, " + attempted + " retries, " + selected + " selected");
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const [id, flag, ...extra] = process.argv.slice(2);
  assert.ok(extra.length === 0 && (flag === undefined || flag === "--resume"));
  run(id, flag === "--resume").catch(error => { console.error(error.message); process.exitCode = 1; });
}
