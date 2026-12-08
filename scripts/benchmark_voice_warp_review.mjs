// Offline comparison with archived synthetic speech. No app endpoint imports this module.
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import path from "node:path";
import {fileURLToPath} from "node:url";
import {packTrial} from "./benchmark_reference_delta.mjs";
import {
  enrollment, loadPcm, studyHash, readJson, saveJson, saveRendered, trialDir,
} from "./benchmark_voice_browser_fixtures.mjs";
import {createVoiceLabModel} from "./voice_lab_model.mjs";
import smoke from "./voice_smoke_worker.js";

const python = fileURLToPath(new URL("../.care4/voice-models/reference-runtime/bin/python", import.meta.url));
const script = fileURLToPath(new URL("./benchmark_voice_formant_warp.py", import.meta.url));

async function verifyExtras(takes) {
  const weights = ["model-1.bin","model-2.bin","model-3.bin"].map(name =>
    [name, path.join(smoke.assets, "wav2vec2-base-960h", "q4-" + name)]);
  const accepted = takes.slice(0, 2);
  await smoke.withWorker("asr-worker.js", weights, async recognize => {
    for (const take of takes.slice(2)) {
      assert.equal(take.sampleRate, 16000);
      const heard = await recognize({sampleRate:16000,samples:take.samples.slice()});
      const expected = enrollment[take.promptId].toLowerCase().replace(/[.!?]$/u, "");
      if (heard?.text === expected) accepted.push(take);
    }
  });
  return accepted;
}

function warpTrial(targets, matched, archived) {
  const input = packTrial(targets, matched, archived);
  let result;
  try {
    result = spawnSync(python, ["-I","-B",script,"--synthetic-formant-trial"], {
      input, timeout:60000, killSignal:"SIGKILL", maxBuffer:20*1024*1024,
      env:{OMP_NUM_THREADS:"1",OPENBLAS_NUM_THREADS:"1"},
    });
    assert.equal(result.status, 0, "Local synthetic spectral-warp worker failed");
    const bytes = result.stdout;
    const offsets = Array.from({length:4}, (_,i) => Number(bytes.readFloatLE(4*i).toFixed(3)));
    assert.ok(offsets.every(n => [-0.05,-0.025,0,0.025,0.05].includes(n)));
    const audio = [];
    let position = 16;
    for (const original of archived) {
      const sampleRate = bytes.readUInt32LE(position), count = bytes.readUInt32LE(position + 4);
      assert.equal(sampleRate, original.sampleRate);
      assert.equal(count, original.samples.length);
      position += 8;
      const samples = Float32Array.from({length:count}, (_,i) => bytes.readFloatLE(position + 4*i));
      assert.ok(samples.every(v => Number.isFinite(v) && Math.abs(v) <= 1));
      if (offsets.every(n => n === 0)) assert.deepEqual(samples, original.samples);
      audio.push({sampleRate, samples});
      position += 4*count;
    }
    assert.equal(position, bytes.length);
    return {offsets, audio};
  } finally {
    input.fill(0);
    result?.stdout?.fill(0);
  }
}

async function main() {
  assert.ok(process.argv.length === 3 || process.argv.length === 4);
  const dir = await trialDir(process.argv[2]);
  const panel = process.argv[3] ?? "historical";
  assert.ok(["historical","confirmation"].includes(panel));
  const stimuli = await readJson(dir, panel+"-stimuli.json");
  const primary = await readJson(dir, panel+"-candidate.json");
  assert.equal(stimuli.protocolSha256, studyHash(panel));
  assert.equal(primary.protocolSha256, studyHash(panel));
  let prior;
  if (panel === "confirmation") {
    const training = await readJson(dir, "historical-stimuli.json");
    const measured = await readJson(dir, "historical-warp.json");
    assert.equal(training.protocolSha256,studyHash("historical"));
    assert.equal(measured.protocolSha256,studyHash("historical"));
    prior = measured.fits.filter(f => f.warpOffsets.every(x=>x===0)).map(f => ({
      digests:training.clips.filter(r=>r.speaker===f.speaker).map(r=>[r.promptId,r.sha256]),
      fit:f,
    }));
  }
  const fits = [], outputs = [];
  for (const previous of primary.fits) {
    const {speaker} = previous;
    const takes = [], matched = [], archived = [];
    let result, model, profile;
    try {
      const recordings = stimuli.clips.filter(r=>r.speaker===speaker);
      // The cross-generator control uses exactly the same enrollment in both panels.
      // A previously measured identity transform can be reused without generating more speech.
      const known = prior?.find(p=>p.digests.length === recordings.length &&
        recordings.every((r,i)=>r.promptId===p.digests[i][0] && r.sha256===p.digests[i][1]));
      const cases = primary.outputs.filter(r => r.speaker === speaker);
      assert.equal(cases.length, 4);
      if (known) {
        assert.deepEqual(previous.enrollment,known.fit.enrollment);
        for (const r of cases) {
          const original=await loadPcm(dir,r.high);
          try { outputs.push(await saveRendered(dir,panel,"warp",speaker,r.text,original)); }
          finally { original.samples.fill(0); }
        }
        fits.push({...previous,warpOffsets:known.fit.warpOffsets,usedPromptIds:known.fit.usedPromptIds,
          reusedIdenticalEnrollment:true});
        continue;
      }
      for (const r of recordings) {
        takes.push({promptId:r.promptId, ...await loadPcm(dir, r)});
      }
      const accepted = await verifyExtras(takes);
      assert.ok(accepted.length >= 4 && accepted.length === previous.enrollment.used);
      model = await createVoiceLabModel({inverseCalibration:true,referenceClassifier:false});
      const fitted = await model.fitReadings(takes,{synthesis:true,analysis:false});
      profile = fitted.profile;
      assert.ok(profile);
      assert.deepEqual(fitted.enrollment, previous.enrollment);
      for (const take of accepted) {
        matched.push(await model.synthesizeText(profile,enrollment[take.promptId],{wordRepair:true}));
      }
      model.revoke(profile);
      profile = null;
      await model.close();
      model = null;
      for (const r of cases) archived.push(await loadPcm(dir,r.high));
      result = warpTrial(accepted, matched, archived);
      fits.push({...previous,warpOffsets:result.offsets,usedPromptIds:accepted.map(t => t.promptId)});
      for (const [i,r] of cases.entries()) {
        outputs.push(await saveRendered(dir,panel,"warp",speaker,r.text,result.audio[i]));
      }
      console.error("Finished "+panel+" formant trial for synthetic speaker " + (speaker + 1) + ".");
    } finally {
      for (const a of [...takes,...matched,...archived,...result?.audio??[]]) a.samples.fill(0);
      if (profile) model?.revoke(profile);
      await model?.close();
    }
  }
  await saveJson(dir,panel+"-warp.json",{
    panel,arm:"warp",protocolSha256:studyHash(panel),fits,outputs,failures:[],
    source:"Archived combined inverse-calibration and word-repair waveforms",
  });
}

main().catch(error => { console.error("Synthetic formant trial failed.", error.message); process.exitCode=1; });
