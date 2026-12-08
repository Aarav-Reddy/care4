// Offline benchmark restricted to the seeded public fixture protocol and known model arms.
import assert from "node:assert/strict";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {mkdtemp,writeFile} from "node:fs/promises";
import {protocol,protocolHash,specification,studyHash,trialDir,checkedDir,root,readJson,saveJson,loadPcm,saveRendered} from "./benchmark_voice_browser_fixtures.mjs";
import {createVoiceLabModel} from "./voice_lab_model.mjs";
import {comparisonWave} from "./voice_listening_comparison.mjs";
import {describe,distances} from "./benchmark_voice_lab.mjs";
import {syntheticSpeakerMatrix,evaluationModels} from "./benchmark_voice_enrollment.mjs";
import smoke from "./voice_smoke_worker.js";

const kinds=["two","six","candidate"];
const mean=values=>values.length?values.reduce((s,v)=>s+v,0)/values.length:null;
const words=s=>s.toLowerCase().match(/[a-z]+(?:'[a-z]+)*/gu)??[];
export function alignedWords(expected,heard,meaning=[],negation){
  const a=words(expected),b=words(heard);
  const dp=Array.from({length:a.length+1},()=>new Uint16Array(b.length+1));
  for(let i=0;i<=a.length;i++)dp[i][0]=i;
  for(let j=0;j<=b.length;j++)dp[0][j]=j;
  for(let i=1;i<=a.length;i++)for(let j=1;j<=b.length;j++){
    dp[i][j]=Math.min(dp[i-1][j-1]+Number(a[i-1]!==b[j-1]),1+dp[i-1][j],1+dp[i][j-1]);
  }
  const edits=[],matches=new Set();let i=a.length,j=b.length;
  while(i||j){
    const score=dp[i][j];
    if(i&&j&&score===dp[i-1][j-1]+Number(a[i-1]!==b[j-1])){
      if(a[i-1]===b[j-1])matches.add(i-1);
      else edits.push({type:"S",at:i-1,expected:a[i-1],heard:b[j-1]});
      i--;j--;
    }else if(i&&score===1+dp[i-1][j]){
      edits.push({type:"D",at:i-1,expected:a[--i]});
    }else{
      edits.push({type:"I",at:i,heard:b[--j]});
    }
  }
  edits.reverse();
  const missing=meaning.filter(token=>!a.some((v,k)=>v===token&&matches.has(k)));
  const changedPolarity=edits.filter(e=>[e.heard,e.expected].some(v=>v&&/^(not|no|never|without|cannot|[a-z]+n't)$/u.test(v)));
  return {heard,words:a.length,errors:edits.length,substitutions:edits.filter(e=>e.type==="S").length,
    deletions:edits.filter(e=>e.type==="D").length,insertions:edits.filter(e=>e.type==="I").length,edits,
    lostMeaningMarkers:missing,lostNegation:Boolean(negation&&missing.includes(negation)),polarityEdits:changedPolarity};
}
export function summarizeRanks(refs,outputs,matrix,count,texts){
  const cases=[],natural=[];
  const ref=(s,t)=>refs.findIndex(r=>r.speaker===s&&r.text===t);
  function choices(index,text,excludeSame){
    return Array.from({length:count},(_,s)=>mean(Array.from({length:texts},(__,t)=>t)
      .filter(t=>excludeSame?t!==text:t===text).map(t=>matrix[index][ref(s,t)])));
  }
  function rank(by,s){return {matched:by[s],wrong:by.filter((_,k)=>k!==s),
    margin:by[s]-Math.max(...by.filter((_,k)=>k!==s)),rank:1+by.filter((v,k)=>k!==s&&v>=by[s]).length};}
  for(const [i,r] of refs.entries())natural.push({speaker:r.speaker,text:r.text,...rank(choices(i,r.text,true),r.speaker)});
  for(const [i,r] of outputs.entries()){
    const p=refs.length+i;
    cases.push({speaker:r.speaker,text:r.text,sameText:rank(choices(p,r.text,false),r.speaker),
      crossText:rank(choices(p,r.text,true),r.speaker)});
  }
  const stats=rows=>({completed:rows.length,planned:count*texts,correct:rows.filter(r=>r.rank===1).length,
    meanMatched:mean(rows.map(r=>r.matched)),meanWrong:mean(rows.flatMap(r=>r.wrong)),meanMargin:mean(rows.map(r=>r.margin))});
  return {referenceControl:stats(natural),referenceCases:natural,sameText:stats(cases.map(r=>r.sameText)),
    crossText:stats(cases.map(r=>r.crossText)),cases};
}
export async function analyzeWords(dir,rows,spec,{allowUnavailable=false}={}){
  if(!rows.length)return [];
  const files=["model-1.bin","model-2.bin","model-3.bin"].map(p=>[p,path.join(smoke.assets,"wav2vec2-base-960h","q4-"+p)]);
  const out=[];
  await smoke.withWorker("asr-worker.js",files,async send=>{
    for(const r of rows){
      const a=await loadPcm(dir,r.low);
      try{
        const result=await send({samples:a.samples.slice(),sampleRate:16000}),item=spec.sentences[r.text];
        if(allowUnavailable&&result?.error===true){out.push(null);continue;}
        assert.equal(typeof result?.text,"string");
        out.push({speaker:r.speaker,text:r.text,seconds:a.samples.length/16000,
          ...alignedWords(item.text,result.text,item.meaning,item.negation)});
      } finally{a.samples.fill(0);}
    }
  });
  return out;
}
async function render(dir,panel,arm){
  const data=await readJson(dir,panel+"-stimuli.json"),spec=specification(panel);
  assert.equal(data.protocolSha256,studyHash(panel));
  const fits=[],outputs=[],failures=[];
  for(const [speaker] of spec.speakers.entries()){
    const target=[],model=await createVoiceLabModel(modelOptions(arm));
    let profile;
    try{
      for(const r of data.clips.filter(r=>r.speaker===speaker).slice(0,arm==="two"?2:6)){
        target.push({promptId:r.promptId,...await loadPcm(dir,r)});
      }
      let fit;
      try { fit=await model.fitReadings(target,{synthesis:true,analysis:false}); }
      catch {
        fits.push({speaker,accepted:false,enrollment:null});
        failures.push({speaker,stage:"fitReadings"});
        continue;
      }
      profile=fit.profile;
      fits.push({speaker,accepted:Boolean(profile),enrollment:fit.enrollment??null});
      if(!profile)continue;
      for(const [i,item] of spec.sentences.entries()){
        let a;
        try { a=await model.synthesizeText(profile,item.text,synthesisOptions(arm)); }
        catch { failures.push({speaker,text:i,stage:"synthesizeText"});continue; }
        try{outputs.push(await saveRendered(dir,panel,arm,speaker,i,a));}finally{a.samples.fill(0);}
      }
    }finally{
      for(const t of target)t.samples.fill(0);
      if(profile)model.revoke(profile);
      await model.close();
      process.stderr.write("Rendered "+panel+" "+arm+" synthetic speaker "+(speaker+1)+"/"+spec.speakers.length+".\n");
    }
  }
  await saveJson(dir,panel+"-"+arm+".json",{panel,arm,protocolSha256:studyHash(panel),modelOptions:modelOptions(arm),
    synthesisOptions:synthesisOptions(arm),fits,failures,outputs});
}
function modelOptions(arm){
  return {referenceClassifier:false,inverseCalibration:arm==="candidate"};
}
function synthesisOptions(arm){return arm==="candidate"?{wordRepair:true}:{};}
async function score(dir,panel,arm){
  const data=await readJson(dir,panel+"-stimuli.json");
  const batch=arm==="reference"?{outputs:data.reference}:await readJson(dir,panel+"-"+arm+".json");
  await saveJson(dir,panel+"-"+arm+"-score.json",await scoreBatch(dir,panel,arm,batch,data));
}

export async function scoreBatch(dir,panel,arm,batch,data){
  const spec=specification(panel);
  assert.equal(data.protocolSha256,studyHash(panel));
  if(arm!=="reference")assert.equal(batch.protocolSha256,studyHash(panel));
  const rows=await analyzeWords(dir,batch.outputs,spec);
  const lengths=spec.sentences.map(s=>words(s.text).length);
  const expectedWords=spec.speakers.length*lengths.reduce((s,v)=>s+v,0);
  const acoustic=[],clips=[];
  let similarity=null;
  try{
    if(arm!=="reference"){
      for(const r of [...data.reference,...batch.outputs])clips.push({pcm:(await loadPcm(dir,r.low)).samples});
      const nr=data.reference.length;
      // The scorer accepts multiples of four. Padding is never indexed or included in a result.
      while(clips.length<16 || clips.length%4)clips.push({pcm:clips[0].pcm.slice()});
      similarity=summarizeRanks(data.reference,batch.outputs,await syntheticSpeakerMatrix(clips),spec.speakers.length,spec.sentences.length);
      const targetFeatures=clips.slice(0,nr).map(r=>describe(r.pcm));
      for(const [i,r] of batch.outputs.entries()){
        const target=data.reference.findIndex(x=>x.speaker===r.speaker&&x.text===r.text);
        acoustic.push({speaker:r.speaker,text:r.text,...distances(targetFeatures[target],describe(clips[nr+i].pcm))});
      }
    }
  }finally{for(const c of clips)c.pcm.fill(0);}
  const accuracy={clips:rows.length,plannedClips:spec.speakers.length*4,plannedWords:expectedWords};
  for(const key of ["words","errors","substitutions","deletions","insertions"])accuracy[key]=rows.reduce((s,r)=>s+r[key],0);
  accuracy.lostNegations=rows.filter(r=>r.lostNegation).length;
  accuracy.lostMeaningMarkers=rows.reduce((s,r)=>s+r.lostMeaningMarkers.length,0);
  accuracy.polarityEdits=rows.reduce((s,r)=>s+r.polarityEdits.length,0);
  const bySpeaker=spec.speakers.map((label,speaker)=>{
    const spoken=rows.filter(r=>r.speaker===speaker);
    const levels=similarity?.cases.filter(r=>r.speaker===speaker);
    return {speaker,label,completed:spoken.length,planned:spec.sentences.length,
      words:spoken.reduce((s,r)=>s+r.words,0),errors:spoken.reduce((s,r)=>s+r.errors,0),
      lostNegations:spoken.filter(r=>r.lostNegation).length,
      crossTextFirst:levels?levels.filter(r=>r.crossText.rank===1).length:null,
      meanCrossTextMargin:levels?mean(levels.map(r=>r.crossText.margin)):null};
  });
  return {panel,arm,protocolSha256:studyHash(panel),fits:batch.fits??[],failures:batch.failures??[],
    hashes:batch.outputs.map(r=>({speaker:r.speaker,text:r.text,pcm16kSha256:r.low.sha256})),
    similarity,accuracy,acoustic,bySpeaker,rows};
}
export function verdict(panel,arms,after="candidate"){
  const cand=arms[after],count=specification(panel).speakers.length*4,criteria={};
  criteria.complete=[arms.two,arms.six,cand].every(a=>a.rows.length===count);
  const compare={};
  for(const baseline of ["two","six"]){
    const before=arms[baseline],deltas=[];
    for(const c of cand.rows){
      const b=before.rows.find(r=>r.text===c.text&&r.speaker===c.speaker);
      if(!b)continue;
      const rc=cand.similarity.cases.find(r=>r.speaker===c.speaker&&r.text===c.text).crossText;
      const rb=before.similarity.cases.find(r=>r.speaker===c.speaker&&r.text===c.text).crossText;
      const hashOf=a=>a.hashes?.find(r=>r.speaker===c.speaker&&r.text===c.text)?.pcm16kSha256;
      deltas.push({speaker:c.speaker,text:c.text,wordErrorChange:c.errors-b.errors,
        waveformChanged:hashOf(cand)&&hashOf(before)?hashOf(cand)!==hashOf(before):null,
        newMeaningLoss:c.lostMeaningMarkers.filter(w=>!b.lostMeaningMarkers.includes(w)),
        recoveredMeaning:b.lostMeaningMarkers.filter(w=>!c.lostMeaningMarkers.includes(w)),
        crossTextMarginChange:rc.margin-rb.margin,correctBefore:rb.rank===1,correctAfter:rc.rank===1});
    }
    const correctDelta=cand.similarity.crossText.correct-before.similarity.crossText.correct;
    compare[baseline]={crossTextCorrectChange:correctDelta,wordErrorChange:cand.accuracy.errors-before.accuracy.errors,
      newMeaningLosses:deltas.reduce((s,r)=>s+r.newMeaningLoss.length,0),deltas};
    criteria[baseline+"Retrieval"]=panel!=="historical"&&baseline==="two"?correctDelta>0:correctDelta>=0;
    criteria[baseline+"WordErrors"]=cand.accuracy.words===before.accuracy.words&&compare[baseline].wordErrorChange<=0;
    criteria[baseline+"Meaning"]=compare[baseline].newMeaningLosses===0;
  }
  criteria.negations=cand.accuracy.lostNegations===0;
  return {accepted:Object.values(criteria).every(Boolean),criteria,compare};
}
export async function listeningSamples(dir,panel="fresh",diagnostic=false){
  assert.ok(["fresh","preference"].includes(panel));
  assert.ok(!diagnostic||panel==="preference");
  const spec=specification(panel),listen=diagnostic?{speakers:[1],sentence:1,order:["reference","two","candidate"]}:
    spec.listening??{speakers:[0,1],sentence:0,order:["reference","two","candidate"]};
  const ref=await readJson(dir,panel+"-stimuli.json"),two=await readJson(dir,panel+"-two.json"),candidate=await readJson(dir,panel+"-candidate.json");
  const base=await checkedDir(path.join(root,".care4/voice-evaluation"));
  let dest;
  if(diagnostic){
    const manifest=await readJson(dir,"preference-listening.json");
    const folder=path.dirname(manifest.examples[0].path);
    assert.match(folder,/^\.care4\/voice-evaluation\/preference-listening-[A-Za-z0-9]{6}$/u);
    dest=await checkedDir(path.join(root,folder));
  }else dest=await mkdtemp(path.join(base,panel+"-listening-"));
  const examples=[];
  for(const speaker of listen.speakers){
    const records=[ref.reference,two.outputs,candidate.outputs].map(rows=>rows.find(r=>r.speaker===speaker&&r.text===listen.sentence));
    if(records.some(r=>!r)){examples.push({speaker,available:false});continue;}
    const clips=[];
    try{
      for(const r of records)clips.push(await loadPcm(dir,r.high));
      const comparison=comparisonWave(clips);
      const prefix=diagnostic?"diagnostic-lost-rank-":"";
      const file=path.join(dest,prefix+"reference-two-candidate-speaker-"+speaker+".wav");
      try{await writeFile(file,comparison.wav,{flag:"wx",mode:0o600});}
      finally{comparison.wav.fill(0);}
      examples.push({speaker,available:true,sentence:spec.sentences[listen.sentence].text,order:listen.order,
        path:path.relative(root,file),gains:comparison.gains,seconds:comparison.seconds,gapSeconds:0.65});
    }finally{for(const a of clips)a.samples.fill(0);}
  }
  return examples;
}
async function report(dir){
  const panels={};
  for(const [name,spec] of Object.entries(protocol.panels)){
    const arms={};
    for(const arm of ["reference",...kinds])arms[arm]=await readJson(dir,name+"-"+arm+"-score.json");
    panels[name]={speakers:spec.speakers,sentences:spec.sentences.map(x=>x.text),gate:verdict(name,arms),arms};
  }
  const listening=await listeningSamples(dir);
  console.log(JSON.stringify({protocolSha256:protocolHash,verificationModel:evaluationModels.speakerVerification,
    testedArms:{two:"Two-reading original profile.",six:"Six-reading consensus profile.",
      candidate:"Six-reading inverse calibration and word repair. Each mechanism can retain the original result.",
      separateHistoricalAblation:"docs/research/voice-word-repair-browser-evaluation.json"},
    asr:"Pinned local Wav2Vec2-base-960h q4. The candidate also checks with this recognizer, so it is not independent.",
    actualGapSeconds:0.65,scoring:"The same-text wrong control compares other source voices to the given clone. Cross-text uses all other three reference sentences per speaker.",
    accepted:Object.values(panels).every(p=>p.gate.accepted),panels,listening},null,2));
}
async function main(){
  const [action,id,panel,arm]=process.argv.slice(2);
  const dir=await trialDir(id);
  if(action==="report"){assert.equal(process.argv.length,4);return report(dir);}
  assert.ok((Object.hasOwn(protocol.panels,panel)||["confirmation","preference"].includes(panel)) && [...kinds,"reference","qwen","warp"].includes(arm));
  if(action==="render"){assert.ok(kinds.includes(arm));await render(dir,panel,arm);}
  else if(action==="score")await score(dir,panel,arm);
  else throw new Error("Expected render, score, or report.");
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  main().catch(e=>{console.error("Browser synthetic evaluation failed.",e.message);process.exitCode=1;});
}
