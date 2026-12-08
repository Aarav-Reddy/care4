// Offline paired experiment. Accept only hashed public fixtures from the fixed synthetic panel.
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {createHash} from "node:crypto";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {enrollment, loadPcm, readJson, root, saveJson, saveRendered, specification, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {scoreBatch} from "./benchmark_voice_browser_trial.mjs";
import {compareArms} from "./benchmark_voice_paired_review.mjs";
import {basePracticePhones} from "./voice_lab_text.mjs";

const panel = "preference";
const arms = ["qwentwo", "qwen"];
const protocol = await readFile(new URL("../docs/research/voice-qwen-trial-protocol.json", import.meta.url));
const qwenProtocolSha256 = createHash("sha256").update(protocol).digest("hex");
const rankingProtocol = await readFile(new URL("../docs/research/voice-qwen-ranking-protocol.json", import.meta.url));
const rankingProtocolSha256 = createHash("sha256").update(rankingProtocol).digest("hex");

function phoneFeatures(text) {
  const symbols = new Set(), adjacent = new Set();
  for (const word of text.toLowerCase().match(/[a-z]+(?:'[a-z]+)*/gu) ?? []) {
    const phones = Array.from(basePracticePhones(word).replace(/[ˈˌ]/gu, ""));
    for (let i = 0; i < phones.length; i++) {
      symbols.add(phones[i]);
      if (i > 0) adjacent.add(phones[i - 1] + phones[i]);
    }
  }
  return [symbols, adjacent];
}

export function selectContextPair(text, referenceTexts) {
  assert.ok(referenceTexts.length >= 2 && referenceTexts.length <= 6);
  const target = phoneFeatures(text);
  const sources = referenceTexts.map(phoneFeatures);
  let best, highest = -1;
  for (let left = 0; left < sources.length - 1; left++) {
    for (let right = left + 1; right < sources.length; right++) {
      let score = 0;
      for (const [i, wanted] of target.entries()) {
        const hits = [...wanted].filter(x => sources[left][i].has(x) || sources[right][i].has(x)).length;
        score += hits / Math.max(1, wanted.size);
      }
      if (score > highest) {
        best = [left, right];
        highest = score;
      }
    }
  }
  return best;
}

export function packTakes(takes, sentences, seeds, withContext = false) {
  assert.deepEqual(takes.map(t => t.promptId), Object.keys(enrollment));
  assert.ok(sentences.length >= 1 && sentences.length <= 4 && seeds.length === sentences.length);
  const referenceTexts = Object.values(enrollment);
  const header = {referenceTexts, sentences, seeds};
  if (withContext) header.contextPairs = sentences.map(text => selectContextPair(text, referenceTexts));
  const metadata = Buffer.from(JSON.stringify(header));
  const prefix = Buffer.alloc(4);
  prefix.writeUInt32LE(metadata.length);
  const chunks = [prefix, metadata];
  try {
    for (const {sampleRate, samples} of takes) {
      assert.ok(sampleRate === 16000 && samples instanceof Float32Array);
      assert.ok(samples.length >= 4000 && samples.length <= 6 * sampleRate && samples.every(x => Number.isFinite(x) && Math.abs(x) <= 1));
      const bytes = Buffer.alloc(8 + 4 * samples.length);
      bytes.writeUInt32LE(sampleRate);
      bytes.writeUInt32LE(samples.length, 4);
      for (const [i, value] of samples.entries()) bytes.writeFloatLE(value, 8 + 4 * i);
      chunks.push(bytes);
    }
    return Buffer.concat(chunks);
  } finally { for (const chunk of chunks) chunk.fill(0); }
}

export function unpackPair(bytes, texts, selectedArm = null) {
  assert.ok(selectedArm === null || arms.includes(selectedArm));
  const renderArms = selectedArm === null ? arms : [selectedArm];
  let offset = 0;
  const outputs = [];
  for (const text of texts) {
    for (const arm of renderArms) {
      assert.ok(offset + 8 <= bytes.length);
      const sampleRate = bytes.readUInt32LE(offset), count = bytes.readUInt32LE(offset + 4);
      offset += 8;
      assert.ok(sampleRate === 24000 && count >= 6000 && count <= 15 * sampleRate && offset + 4 * count <= bytes.length);
      const samples = Float32Array.from({length:count}, (_, i) => bytes.readFloatLE(offset + 4 * i));
      assert.ok(samples.every(x => Number.isFinite(x) && Math.abs(x) <= 1));
      outputs.push({arm, text, sampleRate, samples});
      offset += 4 * count;
    }
  }
  assert.equal(offset, bytes.length);
  return outputs;
}

export function renderQwenTakes(takes, sentences, seeds, withContext = false, selectedArm = null) {
  const flags = {qwentwo:"--synthetic-context-retry-two", qwen:"--synthetic-context-retry-six"};
  assert.ok(selectedArm === null || (withContext && arms.includes(selectedArm)));
  const flag = selectedArm === null
    ? (withContext ? "--synthetic-context-trial" : "--synthetic-trial") : flags[selectedArm];
  const input = packTakes(takes, sentences, seeds, withContext);
  let result;
  try {
    result = spawnSync(path.join(root, ".care4/voice-models/reference-runtime/bin/python"),
      ["-I", "-B", path.join(root, "scripts/benchmark_qwen_voice.py"), flag], {
        input, cwd:root, timeout:900000, killSignal:"SIGKILL", maxBuffer:16 * 1024 * 1024,
        env:{HF_HUB_OFFLINE:"1", TRANSFORMERS_OFFLINE:"1", HF_HUB_DISABLE_TELEMETRY:"1", OMP_NUM_THREADS:"2", OPENBLAS_NUM_THREADS:"1"},
      });
    if (result.status !== 0) {
      const diagnostic = result.stderr?.toString("utf8").match(/Qwen failure [A-Za-z]+ [a-zA-Z0-9_.]+:[0-9]+/u)?.[0];
      throw new Error("Qwen generation failed (" + (diagnostic ?? result.signal ?? result.error?.code ?? "worker exit") + ")");
    }
    return unpackPair(result.stdout, sentences.map((_, index) => index), selectedArm);
  } finally {
    input.fill(0);
    result?.stdout?.fill(0);
  }
}

async function render(dir, data, stage) {
  const spec = specification(panel);
  const generated = [];
  const withContext = stage === "context";
  try {
    for (const [speaker] of spec.speakers.entries()) {
      const texts = spec.sentences.map((_, i) => i).filter(i => withContext || (speaker < 2 && i < 2) === (stage === "pilot"));
      if (!texts.length) continue;
      const takes = [];
      try {
        for (const clip of data.clips.filter(x => x.speaker === speaker)) {
          takes.push({promptId:clip.promptId, ...await loadPcm(dir, clip)});
        }
        const rows = renderQwenTakes(takes, texts.map(i => spec.sentences[i].text), texts.map(i => 63000 + 100 * speaker + i), withContext);
        for (const row of rows) {
          generated.push({...row, speaker, text:texts[row.text]});
        }
        process.stderr.write("Rendered both Qwen arms for synthetic speaker " + speaker + ".\n");
      } finally {
        for (const take of takes) take.samples.fill(0);
      }
    }
    for (const arm of arms) {
      const label = withContext ? (arm === "qwentwo" ? "ctxtwo" : "ctxsix") : arm;
      const outputs = [];
      for (const row of generated.filter(x => x.arm === arm)) {
        outputs.push(await saveRendered(dir, panel, label, row.speaker, row.text, row));
      }
      const batch = {panel, arm:label, protocolSha256:studyHash(panel), qwenProtocolSha256, outputs};
      if (withContext) {
        batch.rankingProtocolSha256 = rankingProtocolSha256;
        batch.contextPairs = spec.sentences.map(s => arm === "qwentwo" ? [0, 1] : selectContextPair(s.text, Object.values(enrollment)));
      }
      await saveJson(dir, [panel,label,withContext ? "full" : stage].join("-") + ".json", batch);
    }
  } finally { for (const row of generated) row.samples.fill(0); }
}

export async function scoreQwenStage(dir, data, full) {
  const scores = {};
  for (const arm of arms) {
    const batch = await readJson(dir, panel + "-" + arm + "-pilot.json");
    assert.equal(batch.qwenProtocolSha256, qwenProtocolSha256);
    if (full) {
      const extension = await readJson(dir, panel + "-" + arm + "-extension.json");
      assert.equal(extension.qwenProtocolSha256, qwenProtocolSha256);
      batch.outputs.push(...extension.outputs);
    }
    assert.equal(batch.outputs.length, full ? 16 : 4);
    const expected = data.reference.filter(r=>full || (r.speaker<2&&r.text<2)).map(r=>r.speaker*4+r.text);
    assert.deepEqual(batch.outputs.map(r=>r.speaker*4+r.text).toSorted((a,b)=>a-b),expected.toSorted((a,b)=>a-b));
    scores[arm] = await scoreBatch(dir, panel, arm, batch, data);
  }
  const two = await readJson(dir, panel + "-two-score.json"), candidate = await readJson(dir, panel + "-candidate-score.json");
  return {qwenProtocolSha256, stage:full ? "full" : "pilot", scores, sixVsQwenTwo:compareArms(scores.qwentwo, scores.qwen),
    sixVsCare4Two:compareArms(two, scores.qwen), sixVsCare4Candidate:compareArms(candidate, scores.qwen)};
}

async function main() {
  const [action, id] = process.argv.slice(2);
  assert.equal(process.argv.length, 4);
  assert.ok(["render-pilot", "render-extension", "render-context", "score-pilot", "score-full"].includes(action));
  const dir = await trialDir(id), data = await readJson(dir, panel + "-stimuli.json");
  assert.equal(data.protocolSha256, studyHash(panel));
  if (action.startsWith("render-")) return render(dir, data, action.slice(7));
  console.log(JSON.stringify(await scoreQwenStage(dir, data, action === "score-full"), null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
