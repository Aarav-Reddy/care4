// Measure ranking when the independent evaluator has one reference sentence per voice.
import assert from "node:assert/strict";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {loadPcm, readJson, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {syntheticSpeakerMatrix} from "./benchmark_voice_enrollment.mjs";

export function rankSingleReferences(references, renditions, matrix, voices, texts) {
  const position = new Map(references.map((r, i) => [r.speaker * texts + r.text, i]));
  assert.equal(references.length, voices * texts);
  assert.equal(position.size, references.length);
  const cases = [];
  let pooledFirst = 0;
  for (const [i, rendition] of renditions.entries()) {
    const pooled = Array(voices).fill(0);
    const row = matrix[references.length + i];
    for (let text = 0; text < texts; text++) {
      if (text === rendition.text) continue;
      const similarities = pooled.map((_, speaker) => row[position.get(speaker * texts + text)]);
      assert.ok(similarities.every(Number.isFinite));
      for (const [speaker, value] of similarities.entries()) pooled[speaker] += value;
      const target = similarities[rendition.speaker];
      const rank = 1 + similarities.filter((value, s) => s !== rendition.speaker && value >= target).length;
      cases.push({speaker:rendition.speaker, sentence:rendition.text, referenceSentence:text, rank, similarities});
    }
    if (pooled.every((value, s) => s === rendition.speaker || value < pooled[rendition.speaker])) pooledFirst++;
  }
  return {first:cases.filter(x => x.rank === 1).length, total:cases.length, pooledFirst, cases};
}

async function run() {
  assert.equal(process.argv.length, 3);
  const dir = await trialDir(process.argv[2]);
  const stimuli = await readJson(dir, "preference-stimuli.json");
  assert.equal(stimuli.protocolSha256, studyHash("preference"));
  const arms = {};
  for (const arm of ["two", "candidate", "qwentwo", "qwen", "ctxtwo", "ctxsix"]) {
    const suffixes = arm.startsWith("qwen") ? ["-pilot", "-extension"] : arm.startsWith("ctx") ? ["-full"] : [""];
    const outputs = [];
    for (const suffix of suffixes) {
      const batch = await readJson(dir, "preference-" + arm + suffix + ".json");
      assert.equal(batch.protocolSha256, stimuli.protocolSha256);
      outputs.push(...batch.outputs);
    }
    assert.equal(outputs.length, 16);
    assert.equal(new Set(outputs.map(x => x.speaker * 4 + x.text)).size, 16);
    const clips = [];
    try {
      for (const item of [...stimuli.reference, ...outputs]) clips.push({pcm:(await loadPcm(dir, item.low)).samples});
      arms[arm] = rankSingleReferences(stimuli.reference, outputs, await syntheticSpeakerMatrix(clips), 4, 4);
    } finally {
      for (const clip of clips) clip.pcm.fill(0);
    }
  }
  console.log(JSON.stringify({
    study:stimuli.protocolSha256,
    method:"All other reference sentences separately. The three decisions per clone share voices and audio. Ties count as misses.",
    arms,
  }, null, 2));
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  run().catch(error => { console.error(error.message); process.exitCode = 1; });
}
