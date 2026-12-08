// Repeat the one recovered ranking with four fixed generation seeds.
import assert from "node:assert/strict";
import {mkdtemp, mkdir} from "node:fs/promises";
import path from "node:path";
import {rankCase} from "./benchmark_qwen_expanded_ranking.mjs";
import {checkedDir, loadPcm, readJson, root, saveRendered, specification, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {analyzeWords} from "./benchmark_voice_browser_trial.mjs";
import {syntheticSpeakerMatrix} from "./benchmark_voice_enrollment.mjs";
import {renderQwenTakes} from "./benchmark_voice_qwen_trial.mjs";
import {whisperRows} from "./benchmark_voice_whisper.mjs";

const speaker = 3, text = 1;
const seeds = [83301, 93301, 103301, 113301];
const spec = specification("preference");
const arms = ["ctxtwo", "ctxsix"];
const baseHash = "293555e60b273a0dadbd3b9760395446b21de08672bea97508b96dc55cdeeef2";
const expandedHash = "526306b0c80254db0d7e37bc50b8f8ddb8b13d4c9106252b8fc720233a7593e5";

async function run(id) {
  const dir = await trialDir(id);
  const original = await readJson(dir, "preference-stimuli.json", baseHash);
  const expanded = await readJson(dir, "expanded-stimuli.json", expandedHash);
  assert.equal(original.protocolSha256, studyHash("preference"));
  const sentence = spec.sentences[text].text;
  assert.equal(sentence, "Do not open that blue door.");
  assert.equal(spec.speakers[speaker], "Kitten expr-voice-4-f");
  const takes = [], references = [], rows = [];
  let generated = [];
  try {
    for (const record of original.clips.filter(r => r.speaker === speaker)) {
      takes.push({promptId:record.promptId, ...await loadPcm(dir, record)});
    }
    generated = renderQwenTakes(takes, seeds.map(() => sentence), seeds, true);
    assert.equal(generated.length, 2 * seeds.length);
    const gallery = [...original.reference, ...expanded.reference].sort((a, b) => a.speaker - b.speaker || a.text - b.text);
    assert.equal(gallery.length, 36);
    for (const [index, r] of gallery.entries()) {
      assert.equal(4 * r.speaker + r.text, index);
      references.push({pcm:(await loadPcm(dir, r.low)).samples});
    }
    const parent = await checkedDir(path.join(root, ".care4/voice-evaluation"));
    const folder = await mkdtemp(path.join(parent, "ranking-repeat-"));
    for (const [index, seed] of seeds.entries()) {
      const destination = path.join(folder, String(seed));
      await mkdir(destination, {mode:0o700});
      const pair = generated.filter(r => r.text === index);
      assert.deepEqual(pair.map(r => r.arm), ["qwentwo", "qwen"]);
      const entries = [], query = [];
      try {
        for (const [i, r] of pair.entries()) {
          const entry = await saveRendered(destination, "preference", arms[i], speaker, text, r);
          entries.push({kind:arms[i], ...entry});
          query.push({pcm:(await loadPcm(destination, entry.low)).samples});
        }
        // The native scorer accepts multiples of four. The last two padding columns are never scored.
        const scores = await syntheticSpeakerMatrix([...references, ...query, ...query]);
        const wav2vec = await analyzeWords(destination, entries, spec);
        const whisper = (await whisperRows(destination, "preference", entries)).results;
        for (const [i, e] of entries.entries()) {
          assert.equal(whisper[i].sha256, e.low.sha256);
          assert.equal(wav2vec[i].words, 6);
          const similarities = Array.from({length:9}, (_, k) => scores[36 + i].slice(k * 4, k * 4 + 4));
          rows.push({seed, arm:e.kind, rank:rankCase(speaker, text, similarities).crossText,
            wav2vec:wav2vec[i], whisper:whisper[i], high:e.high, low:e.low});
        }
      } finally {
        for (const r of query) r.pcm.fill(0);
      }
    }
    return {speaker, text, source:spec.speakers[speaker], sentence, seeds,
      reason:"The only recovered first place on the original nine-candidate two-passage comparison.",
      sourceManifestSha256:baseHash, expandedManifestSha256:expandedHash,
      audioDirectory:path.relative(root, folder), rows};
  } finally {
    for (const r of takes) r.samples.fill(0);
    for (const r of generated) r.samples.fill(0);
    for (const r of references) r.pcm.fill(0);
  }
}

assert.equal(process.argv.length, 3);
console.log(JSON.stringify(await run(process.argv[2]), null, 2));
