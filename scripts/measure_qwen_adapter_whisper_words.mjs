// Post-hoc coverage diagnostic. It does not participate in the frozen primary decision.
import assert from "node:assert/strict";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {resample} from "./benchmark_voice_lab.mjs";
import {decodeWhisperClips} from "./benchmark_voice_whisper.mjs";
import {arms, compareWord, describeSegment, sentences, speakers, trialName} from "./measure_qwen_adapter_words.mjs";
import {readWave} from "./render_voice_accent_transfer.mjs";
import {validateAdapterOutputs} from "./score_qwen_accent_adapter.mjs";

const rate = 16000;
const minimumProbability = 0.70;
const maximumSeconds = 2;
const tokens = value => typeof value === "string" ? value.toLowerCase().match(/[\p{L}\p{N}]+(?:['’][\p{L}\p{N}]+)*/gu) ?? [] : [];
const caseKey = row => `${row.speaker}-${row.arm}-${row.index}`;
const wordKey = row => `${row.speaker}/${row.index}/${row.word}`;
const mean = values => values.length ? values.reduce((sum, v) => sum + v, 0) / values.length : null;

export function selectWhisperWindows(text, targets, transcript, aligned, clipSeconds) {
  const missing = reason => new Map(targets.map(word => [word, {reason}]));
  const expected = tokens(text);
  if (tokens(transcript).join(" ") !== expected.join(" ")) return missing("script-not-confirmed");
  if (!Array.isArray(aligned) || aligned.length !== expected.length ||
      aligned.some((item, i) => tokens(item?.word).join(" ") !== expected[i])) return missing("timestamp-words-not-confirmed");
  let previousEnd = 0;
  for (const item of aligned) {
    if (!Number.isFinite(item.start) || !Number.isFinite(item.end) || item.start < previousEnd || item.end < item.start)
      return missing("non-monotonic-timestamps");
    previousEnd = item.end;
  }
  return new Map(targets.map(word => {
    const position = expected.indexOf(word);
    assert.ok(position >= 0 && position === expected.lastIndexOf(word), "Target word must have one expected position");
    const {start, end, probability} = aligned[position];
    const timestamp = {start, end, probability:Number.isFinite(probability) ? probability : null};
    if (!Number.isFinite(probability) || probability < minimumProbability || probability > 1)
      return [word, {reason:"word-confidence-below-threshold-or-invalid", timestamp}];
    if (end <= start || end - start > maximumSeconds || end > clipSeconds)
      return [word, {reason:"word-duration-or-bounds", timestamp}];
    return [word, {timestamp}];
  }));
}

function measurement(clip, transcript, aligned) {
  const item = sentences[clip.index];
  const words = selectWhisperWindows(item.text, item.targets, transcript, aligned, clip.pcm.length / rate);
  return new Map([...words].map(([word, window]) => {
    if (window.reason) return [word, window];
    const {start, end} = window.timestamp;
    const description = describeSegment(clip.pcm, Math.round(start * rate), Math.round(end * rate));
    return [word, description ? {sha256:clip.sha256, timestamp:window.timestamp, shape:description.shape,
      start:description.start / rate, end:description.end / rate, relativeStart:description.start / clip.pcm.length} :
      {reason:"insufficient-word-audio", timestamp:window.timestamp}];
  }));
}

export function commonCases(rows, before, after) {
  const eligible = arm => rows.filter(row => row.arm === arm && row.status === "measured");
  const first = eligible(before);
  const second = new Map(eligible(after).map(row => [wordKey(row), row]));
  const pairs = first.flatMap(row => second.has(wordKey(row)) ? [[row, second.get(wordKey(row))]] : []);
  function summarize(field) {
    const beforeMean = mean(pairs.map(([row]) => row[field]));
    const afterMean = mean(pairs.map(([, row]) => row[field]));
    return {before:beforeMean, after:afterMean, change:pairs.length ? afterMean - beforeMean : null};
  }
  return {before, after, common:pairs.length, beforeOnly:first.length - pairs.length, afterOnly:second.size - pairs.length,
    words:pairs.map(([row]) => ({speaker:row.speaker, index:row.index, word:row.word})),
    targetDistance:summarize("targetDistance"), otherDistance:summarize("otherDistance"), margin:summarize("margin")};
}

async function measure(trial) {
  const dir = await checkedDir(path.join(root, ".care4/voice-evaluation", trial));
  const records = validateAdapterOutputs(await readJson(dir, "outputs.json"));
  const clips = [], rows = [], lookup = new Map();
  let decoding;
  try {
    for (const record of records) clips.push({...record, pcm:resample(await readWave(dir, record, 15))});
    decoding = await decodeWhisperClips(clips, {wordTimestamps:true});
    for (const [i, clip] of clips.entries()) {
      lookup.set(caseKey(clip), measurement(clip, decoding.transcripts[i], decoding.wordTimestamps[i]));
    }
    for (const speaker of speakers) for (const arm of arms.slice(1)) for (const [index, {targets}] of sentences.entries()) {
      for (const word of targets) rows.push(compareWord({speaker, arm, index, word}, lookup));
    }
  } finally {
    for (const clip of clips) clip.pcm.fill(0);
    for (const caseWords of lookup.values()) for (const {shape} of caseWords.values()) {
      if (shape) for (const frame of shape) frame.fill(0);
    }
  }
  const armNames = arms.slice(1);
  const summary = armNames.map(arm => {
    const group = rows.filter(row => row.arm === arm);
    const measured = group.filter(row => row.status === "measured");
    return {arm, planned:group.length, measured:measured.length, abstained:group.length - measured.length,
      meanTargetDistance:mean(measured.map(row => row.targetDistance)), meanOtherDistance:mean(measured.map(row => row.otherDistance)),
      meanMargin:mean(measured.map(row => row.margin)), closerToTarget:measured.filter(row => row.margin > 0).length};
  });
  const analysis = trial === "anchor-adapter-v1" ? "Post-hoc fixed-anchor word-alignment coverage diagnostic" :
    "Post-hoc secondary word-alignment coverage diagnostic";
  return {version:1, syntheticOnly:true, trial, analysis,
    model:{name:"Whisper tiny.en", runtime:decoding.runtime, torch:decoding.torch}, sentences,
    methods:{alignment:"Native Whisper cross-attention timestamps with tiny.en alignment heads. The whole decoded transcript and all timestamp words must match the script in sequence.",
      minimumProbability, maximumSeconds,
      distance:"Same time-normalized log-Mel cepstral distance as the primary word measure, with a native Whisper time window.",
      interpretation:"Speaker identity requires independent evidence. The frozen primary Wav2Vec2 decision still uses its registered coverage gate."},
    summary, commonCases:armNames.flatMap((before, i) => armNames.slice(i + 1).map(after => commonCases(rows, before, after))), rows};
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  measure(trialName(process.argv.slice(2))).then(result => process.stdout.write(JSON.stringify(result, null, 2) + "\n"))
    .catch(error => { console.error(error.message); process.exitCode = 1; });
}
