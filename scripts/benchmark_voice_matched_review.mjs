// One held-out, synthetic-only run. No live session or external service can call this benchmark.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {createVoiceLabModel, ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {EXTRA_ENROLLMENT_PROMPTS} from "./voice_enrollment.mjs";
import {basePracticePhones} from "./voice_lab_text.mjs";
import {createKokoroFixture} from "./benchmark_voice_transfer.mjs";
import {createHeldOutKittenFixture} from "./benchmark_voice_accent.mjs";
import {packMetricInputs, scoreFrozenClips, enrollmentPhones} from "./benchmark_voice_enrollment.mjs";
import {convertMatchedTrial} from "./benchmark_reference_delta.mjs";
import {resample, describe, distances, wordErrors} from "./benchmark_voice_lab.mjs";
import smoke from "./voice_smoke_worker.js";

const enroll = {...ENROLLMENT_PROMPTS, ...EXTRA_ENROLLMENT_PROMPTS};
const phones = [
  "sˈɛt ðə wˈIt kˈʌp bɪsˈId mI bˈɛd.",
  "ðə smˈɔːl klˈɒk ɪz nˈɪə ðə wˈɪndQ.",
  "du nˈɒt tˈɜːn ðə lˈIt ˈɒf.",
  "wˈɛə ʃʊd I kˈip ðiz ʃˈuz?",
];
const methods = ["baseline","candidate"];
const copy = a => ({sampleRate:a.sampleRate,samples:a.samples.slice()});
const mean = a => a.length ? a.reduce((s,v)=>s+v,0)/a.length : null;

function inputForAppAsr(a) {
  const step = a.sampleRate/16000;
  const values = new Float32Array(Math.floor(a.samples.length / step));
  for (let i=0;i<values.length;i++) {
    const lo=i*step, hi=Math.min(a.samples.length,(i+1)*step);
    let sum=0;
    for (let j=Math.floor(lo);j<hi;j++) sum+=a.samples[j]*(Math.min(j+1,hi)-Math.max(j,lo));
    values[i]=sum/(hi-lo);
  }
  return values;
}
async function decodeClips(clips) {
  const expected = ["model-1.bin","model-2.bin","model-3.bin"].map(p=>[p,path.join(smoke.assets,"wav2vec2-base-960h","q4-"+p)]);
  const out = [];
  await smoke.withWorker("asr-worker.js",expected,async send => {
    for (const pcm of clips) {
      const rendered=await send({samples:pcm,sampleRate:16000});
      out.push(rendered?.text ?? "");
    }
  });
  return out;
}

export function gate(protocol, similarity, accuracy) {
  const a=similarity.crossText.summary.baseline, b=similarity.crossText.summary.candidate;
  const counts={};
  for (const kind of methods) {
    const rows=similarity.crossText.cases.filter(x=>x.kind===kind && x.margin>0);
    counts[kind]={Kokoro:rows.filter(x=>x.speaker===0).length,Kitten:rows.filter(x=>x.speaker!==0).length};
  }
  const delta={};
  for (const family of Object.keys(counts.baseline)) delta[family]=counts.candidate[family]-counts.baseline[family];
  const threshold=protocol.accept;
  const criteria={
    coverage:a.trials===threshold.completePairedOutputs && b.trials===threshold.completePairedOutputs,
    margin:b.trials>0 && a.trials>0 && b.meanMargin-a.meanMargin>=threshold.minimumMeanCrossTextMarginGain,
    moreCorrect:b.rankedFirst-a.rankedFirst>=threshold.minimumAdditionalFirstPlaceCalls,
    bothFamilies:Object.values(delta).every(v=>v>=threshold.minimumFirstPlaceChangePerGeneratorFamily),
    words:accuracy.candidate.errors-accuracy.baseline.errors<=threshold.maximumAdditionalRecognizedWordErrors,
    negations:accuracy.candidate.lostNegations-accuracy.baseline.lostNegations<=threshold.maximumAdditionalLostNegations,
  };
  return {accepted:Object.values(criteria).every(Boolean),criteria,firstPlaceByFamily:counts,
    meanMarginChange:a.trials&&b.trials?b.meanMargin-a.meanMargin:null,
    additionalFirstPlace:b.rankedFirst-a.rankedFirst,byFamilyChange:delta,
    additionalWordErrors:accuracy.candidate.errors-accuracy.baseline.errors,
    additionalLostNegations:accuracy.candidate.lostNegations-accuracy.baseline.lostNegations};
}

async function main() {
  const protocolBytes=await readFile(new URL("../docs/research/voice-matched-condition-protocol.json",import.meta.url));
  const protocol=JSON.parse(protocolBytes);
  const names=protocol.speakers, texts=protocol.sentences;
  assert.equal(names.length,3); assert.equal(texts.length,4); assert.equal(phones.length,texts.length);
  const sourceModel=await createVoiceLabModel({neuralTone:false,referenceClassifier:false});
  const kokoro=await createKokoroFixture();
  const third=await createHeldOutKittenFixture("expr-voice-4-m");
  const records=[], fits=[];
  async function source(voice,text,ipa) {
    const audio=voice===0 ? await kokoro.render(ipa) :
      voice===1 ? await sourceModel.renderPublicText(text,{mix:0.35,pitchSemitones:3}) :
      await third(text,"PLAIN.STANDARD.CLEAR",null,0.8,basePracticePhones);
    const peak=audio.samples.reduce((highest,v)=>Math.max(highest,Math.abs(v)),0);
    assert.ok(peak>0);
    for (let i=0;i<audio.samples.length;i++) audio.samples[i]*=0.9/peak;
    return audio;
  }
  function record(kind,speaker,text,a) {
    const pcm=resample(copy(a));
    records.push({name:[kind,speaker,text].join("/"),kind,speaker,text,pcm,features:describe(pcm)});
  }
  try {
    for (const [i,text] of texts.entries()) {
      const audio=await sourceModel.renderPublicText(text,{mix:0});
      try {record("stock",-1,i,audio);} finally {audio.samples.fill(0);}
    }
    for (const [speaker,name] of names.entries()) {
      const target=[], pairedDry=[], heldOutDry=[];
      const model=await createVoiceLabModel({neuralTone:false,referenceClassifier:false});
      let profile, arm;
      try {
        for (const [i,text] of texts.entries()) {
          const audio=await source(speaker,text,phones[i]);
          try {record("reference",speaker,i,audio);} finally {audio.samples.fill(0);}
        }
        for (const [id,text] of Object.entries(enroll)) target.push({promptId:id,...await source(speaker,text,enrollmentPhones[id])});
        const copies=target.map(a=>({promptId:a.promptId,...copy(a)}));
        let enrolled;
        try {enrolled=await model.fitReadings(copies,{synthesis:true,analysis:false});}
        finally {for(const a of copies)a.samples.fill(0);}
        profile=enrolled.profile;
        if (!profile) {fits.push({speaker:name,accepted:false,details:enrolled.enrollment});continue;}
        const extras=target.slice(2);
        const transcripts=await decodeClips(extras.map(a=>inputForAppAsr(a)));
        const accepted=target.filter((a,i)=>i<2 || transcripts[i-2]===enroll[a.promptId].toLowerCase().replace(/[.!?]$/u,""));
        if (accepted.length!==enrolled.enrollment.used) {
          fits.push({speaker:name,accepted:false,reason:"Independent prompt confirmation disagreed with app.",details:enrolled.enrollment});
          continue;
        }
        for (const a of accepted) pairedDry.push(await model.synthesizeText(profile,enroll[a.promptId],{neuralTone:false}));
        for (const text of texts) heldOutDry.push(await model.synthesizeText(profile,text,{neuralTone:false}));
        arm=await convertMatchedTrial(accepted,pairedDry,heldOutDry);
        fits.push({speaker:name,accepted:true,usedPrompts:accepted.map(a=>a.promptId),fit:arm.fit});
        for (const kind of methods) for (const [i,a] of arm[kind].entries()) record(kind,speaker,i,a);
      } finally {
        for (const a of [...target,...pairedDry,...heldOutDry,...arm?.baseline??[],...arm?.candidate??[]]) a.samples.fill(0);
        if(profile) model.revoke(profile);
        await model.close();
        process.stderr.write("Finished both paired arms for synthetic speaker "+String(speaker+1)+"/3.\n");
      }
    }
    const payload=packMetricInputs(records), index=records.map(r=>r.name);
    let similarity;
    try {similarity=await scoreFrozenClips(payload,index,true,methods);}
    finally {payload.fill(0);}
    const heard=await decodeClips(records.map(r=>r.pcm.slice()));
    const rows=[], accuracy={};
    for (const [i,r] of records.entries()) {
      const negation=r.text===protocol.negativeSentenceIndex;
      const gold=r.speaker===-1 ? null : records.find(el=>el.kind==="reference" && el.text===r.text && el.speaker===r.speaker);
      rows.push({kind:r.kind,speaker:r.speaker,text:r.text,
        asr:wordErrors(texts[r.text],heard[i]),lostNegation:negation && !/\bnot\b/u.test(heard[i]),
        acoustic:gold ? distances(gold.features,r.features) : null});
    }
    for (const kind of ["reference","stock",...methods]) {
      const group=rows.filter(r=>r.kind===kind);
      accuracy[kind]={clips:group.length,errors:group.reduce((s,r)=>s+r.asr.errors,0),words:group.reduce((s,r)=>s+r.asr.words,0),
        lostNegations:group.filter(r=>r.lostNegation).length};
    }
    const acoustic={};
    for (const kind of methods) {
      const group=rows.filter(r=>r.kind===kind);
      acoustic[kind]=Object.fromEntries(["envelopeDb","pitchSemitones","contourSemitones","durationMs"].map(m=>
        [m,mean(group.map(r=>r.acoustic[m]).filter(Number.isFinite))]));
    }
    const hash=createHash("sha256").update(protocolBytes).digest("hex");
    console.log(JSON.stringify({fixedProtocolSha256:hash,protocol,model:"speechbrain/spkrec-ecapa-voxceleb",
      checkpointSha256:"0575cb64845e6b9a10db9bcb74d5ac32b326b8dc90352671d345e2ee3d0126a2",fits,
      gate:gate(protocol,similarity,accuracy),accuracy,acoustic,similarity,rows},null,2));
  } finally { for (const r of records)r.pcm.fill(0); await sourceModel.close(); await kokoro.close(); await third.close(); }
}
if (process.argv[1] && import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(err=>{console.error("Matched-condition synthetic review failed.",err.message);process.exitCode=1;});
}
