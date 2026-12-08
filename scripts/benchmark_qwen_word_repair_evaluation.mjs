// Evaluate a frozen synthetic-only selection. No evaluator result can change the manifest.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {open, writeFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {rankCase} from "./benchmark_qwen_expanded_ranking.mjs";
import {root, checkedDir, loadPcm, specification, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {alignedWords, scoreBatch} from "./benchmark_voice_browser_trial.mjs";
import {evaluationModels, syntheticSpeakerMatrix} from "./benchmark_voice_enrollment.mjs";
import {lexicalSummary, strictReadingWin} from "./benchmark_voice_head_to_head.mjs";
import {normalizeWhisperWords, whisperRows} from "./benchmark_voice_whisper.mjs";

const panel = "preference";
const spec = specification(panel);
const originalCount = spec.speakers.length;
const textCount = spec.sentences.length;
const planned = originalCount * textCount;
const sourceProtocolSha256 = studyHash(panel);
const repairs = {ctxtwo: "repairtwo", ctxsix: "repairsix"};
const boundedRepairs = {ctxtwo: "boundedtwo", ctxsix: "boundedsix"};
const baselines = ["two", "candidate", ...Object.keys(repairs)];
const rankings = ["fourCandidate", "nineCandidate"];
const recognizers = ["wav2vec", "whisper"];
const acousticFields = ["envelopeDb", "pitchSemitones", "contourSemitones", "durationMs"];
const key = ({speaker, text}) => `${speaker}/${text}`;
const mean = values => values.reduce((sum, value) => sum + value, 0) / values.length;
const audioHashes = ({low, high}) => ({pcm16kSha256: low.sha256, pcm24kSha256: high.sha256});
const waveform = entry => ({pcm16kName: entry.low.name, pcm24kName: entry.high.name, ...audioHashes(entry)});
const editIdentity = ({type, at, expected, heard}) => JSON.stringify([type, at, expected, heard]);
const newEdits = (before, after) => after.filter(edit => !before.some(original => editIdentity(original) === editIdentity(edit)));

async function readBoundJson(dir, name, limit = 512 * 1024) {
  assert.match(name, /^[a-z0-9-]+\.json$/u);
  const handle = await open(path.join(dir, name), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size > 0 && stat.size <= limit);
    const bytes = await handle.readFile();
    return {name, sha256: createHash("sha256").update(bytes).digest("hex"), value: JSON.parse(bytes)};
  } finally {
    await handle.close();
  }
}

export function completeCases(rows, candidateCount = originalCount) {
  assert.equal(rows.length, candidateCount * textCount);
  const sorted = rows.slice().sort((a, b) => a.speaker - b.speaker || a.text - b.text);
  for (const [i, row] of sorted.entries()) {
    assert.equal(row.speaker, Math.floor(i / textCount), `Speaker mismatch at case ${i}`);
    assert.equal(row.text, i % textCount, `Sentence mismatch at case ${i}`);
  }
  return sorted;
}

export function rankScoreList(target, scores) {
  assert.ok(Number.isInteger(target) && target >= 0 && target < scores.length);
  assert.ok(scores.length > 1 && scores.every(Number.isFinite));
  let nearest = target === 0 ? 1 : 0;
  let rank = 1;
  for (const [candidate, value] of scores.entries()) {
    if (candidate === target) continue;
    if (value > scores[nearest]) nearest = candidate;
    if (value >= scores[target]) rank += 1;
  }
  return {rank, matched: scores[target], nearest, margin: scores[target] - scores[nearest], scores};
}

function checkRecordedRanks(speaker, four, nine) {
  const output = {};
  for (const mode of ["sameText", "crossText"]) {
    assert.deepEqual(nine[mode], rankScoreList(speaker, nine[mode].scores));
    const rank = rankScoreList(speaker, nine[mode].scores.slice(0, originalCount));
    assert.deepEqual(rank.scores, four[mode].byReference.map(r => r.cosine));
    assert.equal(rank.rank, four[mode].rank);
    assert.equal(rank.matched, four[mode].matched);
    assert.equal(rank.margin, four[mode].margin);
    output[mode] = rank;
  }
  return output;
}

function lexicalRow(row, sample, sha256, whisper = false) {
  assert.equal(key(row), key(sample));
  const sentence = spec.sentences[sample.text];
  if (whisper) {
    assert.equal(row.sha256, sha256);
    assert.equal(row.expected, sentence.text);
  }
  const transcript = whisper ? normalizeWhisperWords(row.raw) : row.heard;
  const alignment = alignedWords(sentence.text, transcript, sentence.meaning, sentence.negation);
  for (const [field, value] of Object.entries(alignment)) assert.deepEqual(row[field], value);
  if (whisper) return {sha256: row.sha256, raw: row.raw, ...alignment};
  assert.equal(row.seconds, sample.low.samples / 16000);
  return {seconds: row.seconds, ...alignment};
}

async function verifyAudio(dir, entry, verified) {
  for (const [record, rate] of [[entry.low, 16000], [entry.high, 24000]]) {
    assert.equal(record.sampleRate, rate);
    assert.match(record.sha256, /^[a-f0-9]{64}$/u);
    if (verified.has(record.name)) {
      assert.deepEqual(verified.get(record.name), record);
      continue;
    }
    const clip = await loadPcm(dir, record);
    clip.samples.fill(0);
    verified.set(record.name, record);
  }
}

function baseMetadata({speaker, text, ...clip}) {
  return {speaker, text, source: spec.speakers[speaker], sentence: spec.sentences[text].text, ...audioHashes(clip)};
}

export function selectRetry(first, retry) {
  if (first.errors === 0) return {selected: "original", reason: "exact-original"};
  if (!retry) return {selected: "original", reason: "no-usable-retry-transcript"};
  if (retry.errors >= first.errors) return {selected: "original", reason: "retry-has-no-fewer-errors"};
  if (newEdits(first.edits.filter(e => e.type === "D"), retry.edits.filter(e => e.type === "D")).length) {
    return {selected: "original", reason: "retry-adds-deletion"};
  }
  if (retry.lostNegation) return {selected: "original", reason: "retry-loses-negation"};
  if (newEdits(first.polarityEdits, retry.polarityEdits).length) {
    return {selected: "original", reason: "retry-adds-polarity-edit"};
  }
  return {selected: "alternate", reason: "fewer-word-errors"};
}

export function selectBoundedRetries(first, candidates) {
  let bestErrors = first.errors, selectedIndex = -1;
  const reasons = candidates.map((retry, i) => {
    if (bestErrors === 0) return "unused-after-exact";
    const result = selectRetry(first, retry);
    if (result.selected === "original") return result.reason;
    if (retry.errors >= bestErrors) return "no-better-than-earlier-candidate";
    bestErrors = retry.errors;
    selectedIndex = i;
    return result.reason;
  });
  return {selectedIndex, reasons};
}

function summarize(rows) {
  const summary = {cases: rows.length,
    bothRecognizersExactClips: rows.filter(row => recognizers.every(k => row[k].errors === 0)).length,
    bothRecognizersAllTargetWordsClips: rows.filter(row => recognizers.every(k =>
      row[k].substitutions === 0 && row[k].deletions === 0)).length};
  for (const name of rankings) {
    summary[name] = {};
    for (const mode of ["sameText", "crossText"]) {
      const results = rows.map(row => row[name][mode]);
      summary[name][mode] = {first: results.filter(result => result.rank === 1).length,
        meanMatched: mean(results.map(result => result.matched)), meanMargin: mean(results.map(result => result.margin))};
    }
  }
  for (const model of recognizers) summary[model] = lexicalSummary(rows.map(row => row[model]));
  summary.meanAcousticErrors = Object.fromEntries(acousticFields.map(field =>
    [field, mean(rows.map(row => row.acoustic[field]))]));
  return summary;
}

export function compareArms(before, after) {
  const orderedBefore = completeCases(before), orderedAfter = completeCases(after);
  const beforeSummary = summarize(orderedBefore), afterSummary = summarize(orderedAfter);
  const rows = orderedAfter.map((right, i) => {
    const left = orderedBefore[i];
    const row = {speaker: right.speaker, text: right.text, beforeSha256: left.pcm16kSha256, afterSha256: right.pcm16kSha256};
    for (const name of rankings) {
      const a = left[name].crossText, b = right[name].crossText;
      row[name] = {rankBefore: a.rank, rankAfter: b.rank, matchedChange: b.matched - a.matched, marginChange: b.margin - a.margin};
    }
    for (const model of recognizers) {
      const a = left[model], b = right[model];
      row[model] = {wordErrorChange: b.errors - a.errors, deletionChange: b.deletions - a.deletions,
        newWordEdits: newEdits(a.edits, b.edits), newlyLostNegation: b.lostNegation && !a.lostNegation,
        newlyMissingMarkers: b.lostMeaningMarkers.filter(marker => !a.lostMeaningMarkers.includes(marker))};
    }
    return row;
  });
  const result = {matchedCases: rows.length, changedWaveforms: rows.filter(r => r.beforeSha256 !== r.afterSha256).length};
  for (const name of rankings) {
    const a = {cases: beforeSummary.cases, wav2vec: beforeSummary.wav2vec, whisper: beforeSummary.whisper, ...beforeSummary[name].crossText};
    const b = {cases: afterSummary.cases, wav2vec: afterSummary.wav2vec, whisper: afterSummary.whisper, ...afterSummary[name].crossText};
    result[name] = {gainedFirst: rows.filter(r => r[name].rankBefore !== 1 && r[name].rankAfter === 1).length,
      lostFirst: rows.filter(r => r[name].rankBefore === 1 && r[name].rankAfter !== 1).length,
      firstChange: b.first - a.first, meanMatchedChange: b.meanMatched - a.meanMatched, meanMarginChange: b.meanMargin - a.meanMargin,
      strictWin: strictReadingWin(a, b, planned)};
  }
  return {...result, rows};
}

async function scoreNew(dir, stimuli, refs, selections, whisperRuntime) {
  if (!selections.length) return new Map();
  const expandedGroup = refs.slice(planned);
  const scored = new Map();
  const whisper = await whisperRows(dir, panel, selections);
  assert.equal(whisper.runtime, whisperRuntime.runtime);
  assert.equal(whisper.torch, whisperRuntime.torch);
  const words = new Map(whisper.results.map(row => [row.sha256, row]));
  for (let start = 0; start < selections.length; start += planned) {
    const outputs = selections.slice(start, start + planned);
    const score = await scoreBatch(dir, panel, "repair-selected", {protocolSha256: sourceProtocolSha256, outputs}, stimuli);
    const scores = outputs.map(() => []);
    const clips = [];
    async function append(entries) {
      for (const r of entries) clips.push({pcm: (await loadPcm(dir, r.low)).samples});
    }
    for (const group of [refs.slice(0, planned), expandedGroup]) {
      try {
        await append(group);
        await append(outputs);
        while (clips.length % 4) clips.push({pcm: clips[0].pcm.slice()});
        const matrix = await syntheticSpeakerMatrix(clips);
        for (const [i, values] of scores.entries()) values.push(...matrix[group.length + i].slice(0, group.length));
      } finally {
        for (const clip of clips) clip.pcm.fill(0);
        clips.length = 0;
      }
    }
    for (const [i, entry] of outputs.entries()) {
      const hash = entry.low.sha256;
      assert.equal(score.hashes[i].pcm16kSha256, hash);
      assert.equal(key(score.similarity.cases[i]), key(entry));
      const groups = Array.from({length: refs.length / textCount}, (_, speaker) =>
        scores[i].slice(speaker * textCount, (speaker + 1) * textCount));
      const nineCandidate = rankCase(entry.speaker, entry.text, groups);
      const four = score.similarity.cases[i];
      for (const mode of ["sameText", "crossText"]) {
        const values = nineCandidate[mode].scores.slice(0, originalCount);
        assert.deepEqual(values, values.map((_, candidate) => candidate === entry.speaker ? four[mode].matched :
          four[mode].wrong[candidate - Number(candidate > entry.speaker)]));
      }
      const fourCandidate = Object.fromEntries(["sameText", "crossText"].map(mode =>
        [mode, rankScoreList(entry.speaker, nineCandidate[mode].scores.slice(0, originalCount))]));
      scored.set(hash, {fourCandidate, nineCandidate, acoustic: score.acoustic[i],
        wav2vec: lexicalRow(score.rows[i], entry, hash), whisper: lexicalRow(words.get(hash), entry, hash, true)});
    }
  }
  return scored;
}

async function checkBoundedArm(dir, {after, originals, outputs, originalRows, previous, priorDecisions, audit, retryPlan,
  verified, attempts, accepted}) {
  const orderedAudit = completeCases(audit), orderedPrior = completeCases(priorDecisions);
  const previousOutputs = completeCases(previous.outputs);
  const decisions = [];
  for (const [i, item] of orderedAudit.entries()) {
    const prior = orderedPrior[i], entry = outputs[i];
    assert.deepEqual(item.original, originals[i]);
    assert.deepEqual(item.original, prior.original);
    assert.equal(item.originalSeed, prior.originalSeed);
    const first = lexicalRow(item.first, item.original, item.original.low.sha256);
    assert.deepEqual(first, originalRows[i].wav2vec);
    assert.deepEqual(item.first, prior.first);
    assert.deepEqual(previousOutputs[i], prior[prior.selected]);
    assert.deepEqual(selectRetry(first, prior.retry), {selected: prior.selected, reason: prior.reason});
    const candidates = item.candidates;
    if (first.errors === 0) {
      assert.deepEqual(candidates, []);
    } else {
      assert.ok(prior.alternate);
      const addMore = prior.selected === "original" || prior.retry.errors > 0;
      const seeds = [prior.alternateSeed, ...(addMore ? retryPlan.map(r => item.originalSeed + r.offset) : [])];
      assert.deepEqual(candidates.map(candidate => candidate.seed), seeds);
      assert.deepEqual(candidates[0].output, prior.alternate);
      assert.deepEqual(candidates[0].transcript, prior.retry);
    }
    const transcripts = [];
    for (const candidate of candidates) {
      assert.equal(key(candidate.output), key(item));
      await verifyAudio(dir, candidate.output, verified);
      const transcript = candidate.transcript && lexicalRow(candidate.transcript, candidate.output, candidate.output.low.sha256);
      if (transcript && candidate.output.low.sha256 === item.original.low.sha256) assert.deepEqual(transcript, first);
      transcripts.push(transcript);
      attempts.push({arm: after, speaker: item.speaker, text: item.text, seed: candidate.seed});
    }
    const {selectedIndex, reasons} = selectBoundedRetries(first, transcripts);
    const selected = candidates[selectedIndex];
    assert.deepEqual(candidates.map(candidate => candidate.reason), reasons);
    assert.equal(item.selectedSeed, selected?.seed ?? item.originalSeed);
    assert.deepEqual(item.selected, selected?.output ?? item.original);
    assert.deepEqual(entry, item.selected);
    await verifyAudio(dir, entry, verified);
    if (selected) accepted.set(`${after}/${key(entry)}`, transcripts[selectedIndex]);
    decisions.push({speaker: item.speaker, text: item.text, first, originalSeed: item.originalSeed, original: waveform(item.original),
      selectedSeed: item.selectedSeed, selected: waveform(item.selected), candidates: candidates.map((candidate, index) =>
        ({seed: candidate.seed, reason: candidate.reason, output: waveform(candidate.output), transcript: transcripts[index]}))});
  }
  return decisions;
}

async function evaluate(dir, bounded) {
  const reports = await checkedDir(path.join(root, "docs/research"));
  const trialArms = bounded ? boundedRepairs : repairs;
  const [trialTwo, trialSix] = Object.values(trialArms);
  const localFiles = {stimuli: "preference-stimuli.json", expandedStimuli: "expanded-stimuli.json",
    two: "preference-two.json", candidate: "preference-candidate.json", ctxtwo: "preference-ctxtwo-full.json",
    ctxsix: "preference-ctxsix-full.json", repairtwo: "preference-repairtwo-full.json",
    repairsix: "preference-repairsix-full.json", repairDecisions: "word-repair-decisions.json",
    repairAttempt: "word-repair-attempt.json"};
  const publishedFiles = {contextProtocol: "voice-qwen-ranking-protocol.json", expandedProtocol: "voice-qwen-expanded-ranking-protocol.json",
    repairProtocol: "voice-qwen-repair-protocol.json", contextReport: "voice-qwen-head-to-head-context.json",
    expandedReport: "voice-qwen-expanded-ranking.json", whisperReport: "voice-whisper-independent-evaluation.json"};
  if (bounded) {
    Object.assign(localFiles, {boundedtwo: "preference-boundedtwo-full.json", boundedsix: "preference-boundedsix-full.json",
      boundedDecisions: "bounded-word-decisions.json"});
    publishedFiles.boundedProtocol = "voice-qwen-bounded-repair-protocol.json";
  }
  const files = await Promise.all(Object.entries({...localFiles, ...publishedFiles}).map(async ([id, name]) =>
    [id, await readBoundJson(Object.hasOwn(localFiles, id) ? dir : reports, name)]));
  const inputs = Object.fromEntries(files.map(([id, {name, sha256}]) => [id, {name, sha256}]));
  const values = Object.fromEntries(files.map(([id, {value}]) => [id, value]));
  const {contextReport, expandedReport, expandedProtocol, repairProtocol, repairDecisions, boundedProtocol, boundedDecisions, stimuli} = values;
  const contextProtocolSha256 = inputs.contextProtocol.sha256, expandedProtocolSha256 = inputs.expandedProtocol.sha256;
  const repairProtocolSha256 = inputs.repairProtocol.sha256;
  assert.equal(repairProtocol.baselineReportSha256, inputs.contextReport.sha256);
  for (const id of ["stimuli", "ctxtwo", "ctxsix"]) {
    assert.equal(repairProtocol.inputSha256[inputs[id].name], inputs[id].sha256);
  }
  assert.deepEqual(repairProtocol.arms, repairs);
  assert.equal(repairProtocol.casesPerArm, planned);
  assert.equal(repairDecisions.repairProtocolSha256, repairProtocolSha256);
  assert.equal(values.repairAttempt.repairProtocolSha256, repairProtocolSha256);
  const boundedRepairProtocolSha256 = inputs.boundedProtocol?.sha256;
  if (bounded) {
    assert.equal(boundedDecisions.boundedRepairProtocolSha256, boundedRepairProtocolSha256);
    assert.equal(boundedProtocol.panel, panel);
    assert.equal(boundedProtocol.casesPerArm, planned);
    assert.equal(boundedProtocol.repairProtocolSha256, repairProtocolSha256);
    assert.deepEqual(boundedProtocol.arms, {repairtwo: trialTwo, repairsix: trialSix});
    for (const id of ["stimuli", "repairtwo", "repairsix", "repairDecisions"]) {
      assert.equal(boundedProtocol.inputSha256[inputs[id].name], inputs[id].sha256);
    }
  }
  assert.equal(stimuli.protocolSha256, sourceProtocolSha256);
  assert.equal(contextReport.protocols.panel, sourceProtocolSha256);
  assert.equal(contextReport.protocols.ranking, contextProtocolSha256);
  assert.equal(expandedReport.sourceProtocolSha256, sourceProtocolSha256);
  assert.equal(expandedReport.protocolSha256, expandedProtocolSha256);
  assert.deepEqual(expandedReport.candidates, expandedProtocol.candidates);
  assert.deepEqual(expandedReport.evaluator, evaluationModels.speakerVerification);
  assert.ok([expandedProtocolSha256, expandedProtocol.inventoryAmendmentBeforeScoring.initialProtocolSha256]
    .includes(values.expandedStimuli.protocolSha256));

  const verified = new Map();
  const refs = completeCases([...stimuli.reference, ...values.expandedStimuli.reference], expandedReport.candidates.length);
  const listening = completeCases(contextReport.listening.files);
  const sourceRows = completeCases(contextReport.sourceRows);
  const sourceHashes = completeCases(expandedReport.inputs, expandedReport.candidates.length);
  const references = [];
  for (const [i, entry] of refs.entries()) {
    await verifyAudio(dir, entry, verified);
    assert.equal(entry.low.sha256, sourceHashes[i].sha256);
    if (i < planned) {
      assert.equal(entry.low.sha256, sourceRows[i].whisper.sha256);
      assert.equal(entry.high.sha256, listening[i].parts.find(part => part.arm === "reference").sourcePcm24kSha256);
    }
    references.push({speaker: entry.speaker, text: entry.text, ...audioHashes(entry)});
  }

  const rows = {}, decisions = {}, selections = new Map(), attempts = [], accepted = new Map();
  const whisperSource = values.whisperReport.panels.find(item => item.panel === panel);
  for (const arm of baselines) {
    assert.equal(values[arm].protocolSha256, sourceProtocolSha256);
    assert.equal(values[arm].arm, arm);
    const outputs = completeCases(values[arm].outputs);
    const scores = completeCases(contextReport.rows[arm]);
    const expanded = completeCases(expandedReport.rows.filter(row => row.arm === arm));
    rows[arm] = [];
    for (const [i, entry] of outputs.entries()) {
      await verifyAudio(dir, entry, verified);
      const recorded = scores[i], {sameText, crossText} = expanded[i], nineCandidate = {sameText, crossText};
      assert.equal(entry.low.sha256, recorded.pcm16kSha256);
      assert.equal(entry.low.sha256, expanded[i].sha256);
      assert.equal(entry.high.sha256, listening[i].parts.find(part => part.arm === arm).sourcePcm24kSha256);
      if (arm === "two" || arm === "candidate") {
        assert.deepEqual(whisperSource.results.find(row => row.kind === arm && key(row) === key(entry)), recorded.whisper);
      }
      rows[arm].push({...baseMetadata(entry), fourCandidate: checkRecordedRanks(entry.speaker, recorded, nineCandidate), nineCandidate,
        acoustic: recorded.acoustic, wav2vec: lexicalRow(recorded.wav2vec, entry, entry.low.sha256),
        whisper: lexicalRow(recorded.whisper, entry, entry.low.sha256, true)});
    }
  }

  for (const [before, after] of Object.entries(trialArms)) {
    const batch = values[after];
    assert.equal(batch.arm, after);
    assert.equal(batch.protocolSha256, sourceProtocolSha256);
    assert.equal(batch.rankingProtocolSha256, contextProtocolSha256);
    assert.equal(batch.repairProtocolSha256, repairProtocolSha256);
    assert.deepEqual(batch.contextPairs, values[before].contextPairs);
    const originals = completeCases(values[before].outputs), outputs = completeCases(batch.outputs);
    if (bounded) {
      assert.equal(batch.boundedRepairProtocolSha256, boundedRepairProtocolSha256);
      decisions[after] = await checkBoundedArm(dir, {after, originals, outputs, originalRows: rows[before],
        previous: values[repairs[before]], priorDecisions: repairDecisions.arms[repairs[before]], audit: boundedDecisions.arms[after],
        retryPlan: boundedProtocol.additionalRetries, verified, attempts, accepted});
      continue;
    }
    const audit = completeCases(repairDecisions.arms[after]);
    decisions[after] = [];
    for (const [i, entry] of outputs.entries()) {
      const item = audit[i];
      assert.deepEqual(item.original, originals[i]);
      const seed = repairProtocol.seed.base + item.speaker * repairProtocol.seed.speakerStep + item.text;
      assert.equal(item.originalSeed, seed);
      const first = lexicalRow(item.first, item.original, item.original.low.sha256);
      assert.deepEqual(first, rows[before][i].wav2vec);
      assert.equal(item.alternateSeed, first.errors ? seed + repairProtocol.seed.retryOffset : null);
      if (item.alternateSeed !== null) {
        attempts.push({arm: after, speaker: item.speaker, text: item.text, alternateSeed: item.alternateSeed});
        assert.ok(item.alternate, `Missing attempted waveform for ${after} case ${key(item)}`);
      }
      let retry = null;
      if (item.alternate) {
        assert.ok(first.errors > 0);
        assert.equal(key(item.alternate), key(item));
        await verifyAudio(dir, item.alternate, verified);
      }
      if (item.retry) retry = lexicalRow(item.retry, item.alternate, item.alternate.low.sha256);
      if (retry && item.alternate.low.sha256 === item.original.low.sha256) assert.deepEqual(retry, first);
      const expected = selectRetry(first, retry);
      assert.equal(item.selected, expected.selected);
      assert.equal(item.reason, expected.reason);
      assert.deepEqual(entry, item[item.selected]);
      await verifyAudio(dir, entry, verified);
      if (item.selected === "alternate") accepted.set(`${after}/${key(entry)}`, retry);
      decisions[after].push({speaker: item.speaker, text: item.text, ...expected,
        originalSeed: item.originalSeed, alternateSeed: item.alternateSeed, original: audioHashes(item.original),
        alternate: item.alternate ? audioHashes(item.alternate) : null, first, retry});
    }
  }
  if (!bounded) assert.deepEqual(values.repairAttempt.attempts, attempts);
  for (const after of [trialTwo, trialSix]) {
    for (const entry of values[after].outputs) {
      if (!accepted.has(`${after}/${key(entry)}`)) continue;
      const existing = selections.get(entry.low.sha256);
      if (existing) assert.equal(key(existing), key(entry));
      else selections.set(entry.low.sha256, {...entry, kind: after});
    }
  }

  const scored = await scoreNew(dir, stimuli, refs, [...selections.values()], whisperSource);
  for (const [before, after] of Object.entries(trialArms)) {
    rows[after] = completeCases(values[after].outputs).map((entry, i) => {
      const retry = accepted.get(`${after}/${key(entry)}`), original = rows[before][i];
      if (!retry) return {...original, scoreOrigin: before};
      const score = scored.get(entry.low.sha256);
      assert.deepEqual(score.wav2vec, retry);
      return {...baseMetadata(entry), ...score, scoreOrigin: "rescored"};
    });
  }
  const comparisons = Object.fromEntries([[trialTwo, trialSix], ...Object.entries(trialArms),
    ["two", trialSix], ["candidate", trialSix]].map(([before, after]) =>
    [`${before}To${after}`, compareArms(rows[before], rows[after])]));
  const summary = Object.fromEntries(Object.entries(rows).map(([arm, cases]) => [arm, {...summarize(cases),
    bySpeaker: spec.speakers.map((source, speaker) => ({speaker, source, ...summarize(cases.filter(row => row.speaker === speaker))}))}]));
  const retryCounts = bounded ? Object.fromEntries(Object.entries(decisions).map(([arm, items]) => [arm, {
    previousCandidates: items.filter(item => item.candidates.length > 0).length,
    generatedCandidates: items.reduce((sum, item) => sum + Math.max(0, item.candidates.length - 1), 0),
    consideredCandidates: items.reduce((sum, item) => sum + item.candidates.filter(candidate => candidate.reason !== "unused-after-exact").length, 0),
  }])) : undefined;
  const result = {version: 1, panel, scope: "Post hoc evaluation on the same four synthetic speakers and four sentences.",
    sourceProtocolSha256, contextProtocolSha256, expandedProtocolSha256, repairProtocolSha256,
    ...(bounded ? {boundedRepairProtocolSha256} : {}), inputs,
    candidates: {fourCandidate: spec.speakers, nineCandidate: expandedReport.candidates}, references,
    scoring: {crossText: "Mean ECAPA cosine over the three other sentences per candidate. A tie counts against the target.",
      sameText: "ECAPA cosine using the matching sentence, reported as a secondary measure.",
      speaker: expandedReport.evaluator, wav2vec: {model: "Wav2Vec2-base-960h q4", alsoUsedForSelection: true},
      whisper: {model: values.whisperReport.model, sha256: values.whisperReport.sha256, runtime: whisperSource.runtime, torch: whisperSource.torch,
        alsoUsedForSelection: false}, unchanged: "Reuse frozen scores only when both PCM hashes and case identifiers match."},
    validation: {matchedBaselineCases: baselines.length * planned, verifiedReferences: references.length,
      uniqueSelectedRenditionsRescored: scored.size, verifiedPcmFiles: verified.size,
      ...(bounded ? {retryCounts} : {}),
      attempts: attempts.length, selectedAlternates: Object.fromEntries(Object.entries(decisions).map(([arm, items]) =>
        [arm, items.filter(item => accepted.has(`${arm}/${key(item)}`)).length])),
      referenceControls: {fourCandidate: contextReport.referenceRankControl,
        nineCandidate: {first: expandedReport.sourceControl.first, cases: expandedReport.sourceControl.cases}}},
    summary, comparisons, decisions, rows};
  const raw = JSON.stringify(result, null, 2) + "\n";
  const reportName = bounded ? "voice-qwen-bounded-evaluation.json" : "voice-qwen-repair-evaluation.json";
  const target = path.join(reports, reportName);
  try {
    await writeFile(target, raw, {flag: "wx"});
  } catch (error) {
    if (error.code !== "EEXIST") throw error;
    const recorded = await readBoundJson(reports, reportName, 2 * 1024 * 1024);
    assert.deepEqual(recorded.value, result);
  }
  console.log(JSON.stringify({validation: result.validation,
    summary: Object.fromEntries(Object.entries(summary).map(([arm, {bySpeaker, ...totals}]) => [arm, totals])),
    comparisons: Object.fromEntries(Object.entries(comparisons).map(([pair, {rows, ...totals}]) => [pair, totals]))}));
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const [id, mode] = process.argv.slice(2);
  assert.ok(process.argv.length === 3 || process.argv.length === 4 && mode === "bounded");
  await evaluate(await trialDir(id), mode === "bounded");
}
