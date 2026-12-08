// Retrospective synthetic-only ranking. The official four-target studies keep their own scores.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {readFile, writeFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {createHeldOutKittenFixture} from "./benchmark_voice_accent.mjs";
import {enrollment, loadPcm, readJson, saveJson, saveRendered, specification, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {evaluationModels, syntheticSpeakerMatrix} from "./benchmark_voice_enrollment.mjs";
import {basePracticePhones} from "./voice_lab_text.mjs";

const reportDir = new URL("../docs/research/",import.meta.url);
const protocolBytes = await readFile(new URL("voice-qwen-expanded-ranking-protocol.json",reportDir));
const design = JSON.parse(protocolBytes);
const digest = bytes=>createHash("sha256").update(bytes).digest("hex");
const protocolSha256=digest(protocolBytes);
const mean=values=>values.reduce((sum,n)=>sum+n,0)/values.length;
const refKey=r=>4*r.speaker+r.text;
const session=specification("preference");
const originals=4, candidates=design.candidates.length, texts=session.sentences.length;
assert.equal(candidates,9);
assert.equal(texts,4);

export function rankCase(targetSpeaker,textIndex,similarities) {
  assert.ok(Number.isInteger(targetSpeaker) && targetSpeaker>=0 && targetSpeaker<candidates);
  assert.ok(Number.isInteger(textIndex) && textIndex>=0 && textIndex<texts);
  assert.equal(similarities.length,candidates);
  assert.ok(similarities.every(scores=>scores.length===texts && scores.every(Number.isFinite)));
  function rank(scores) {
    const other=scores.map((value,i)=>({value,i})).filter(x=>x.i!==targetSpeaker);
    const nearest=other.reduce((current,x)=>x.value>current.value?x:current);
    const matched=scores[targetSpeaker];
    return {rank:1+other.filter(x=>x.value>=matched).length,matched,nearest:nearest.i,margin:matched-nearest.value,scores};
  }
  return {sameText:rank(similarities.map(scores=>scores[textIndex])),
    crossText:rank(similarities.map(scores=>mean(scores.filter((_,i)=>i!==textIndex))))};
}

export function summarizeCases(rows) {
  assert.ok(rows.length);
  const stats=key=>({first:rows.filter(r=>r[key].rank===1).length,meanMargin:mean(rows.map(r=>r[key].margin))});
  const bySpeaker=[...new Set(rows.map(r=>r.speaker))].sort((a,b)=>a-b).map(speaker=>{
    const group=rows.filter(r=>r.speaker===speaker);
    return {speaker,cases:group.length,sameFirst:group.filter(r=>r.sameText.rank===1).length,
      crossFirst:group.filter(r=>r.crossText.rank===1).length};
  });
  return {cases:rows.length,sameText:stats("sameText"),crossText:stats("crossText"),bySpeaker};
}

async function renderReferences(dir) {
  const reference=[];
  for(let speaker=originals;speaker<candidates;speaker++){
    const preset=design.candidates[speaker].replace("Kitten ","");
    const generate=await createHeldOutKittenFixture(preset);
    try {
      for(const text of Object.values(enrollment)){
        const a=await generate(text,"PLAIN.STANDARD.CLEAR",null,0.8,basePracticePhones);
        a.samples.fill(0);
      }
      for(const [i,{text}] of session.sentences.entries()){
        const a=await generate(text,"PLAIN.STANDARD.CLEAR",null,0.8,basePracticePhones);
        try{
          const peak=a.samples.reduce((p,x)=>Math.max(p,Math.abs(x)),0);
          assert.ok(peak>0);
          for(let j=0;j<a.samples.length;j++)a.samples[j]*=0.9/peak;
          reference.push(await saveRendered(dir,"expanded","ref",speaker,i,a));
        } finally { a.samples.fill(0); }
      }
    } finally { await generate.close(); }
  }
  await saveJson(dir,"expanded-stimuli.json",{protocolSha256,reference});
}

function checkComplete(rows,count) {
  rows.sort((a,b)=>refKey(a)-refKey(b));
  assert.equal(rows.length,count*texts);
  assert.ok(rows.every((r,i)=>r.speaker===Math.floor(i/texts) && r.text===i%texts));
}

async function score(dir) {
  const input=await readJson(dir,"preference-stimuli.json"),expanded=await readJson(dir,"expanded-stimuli.json");
  assert.equal(input.protocolSha256,studyHash("preference"));
  // The inventory clarification changed one optional analysis arm, not the generated stimuli.
  assert.ok([protocolSha256,design.inventoryAmendmentBeforeScoring.initialProtocolSha256].includes(expanded.protocolSha256));
  const refs=[...input.reference,...expanded.reference];
  checkComplete(refs,candidates);
  const queries=[];
  const cloneProtocol=digest(await readFile(new URL("voice-qwen-trial-protocol.json",reportDir)));
  const contextProtocol=digest(await readFile(new URL("voice-qwen-ranking-protocol.json",reportDir)));
  for(const arm of design.renditions){
    const suffixes=arm.startsWith("ctx")?["-full"]:arm.startsWith("qwen")?["-pilot","-extension"]:[""];
    const rows=[];
    for(const suffix of suffixes){
      const batch=await readJson(dir,"preference-"+arm+suffix+".json");
      assert.equal(batch.protocolSha256,input.protocolSha256);
      assert.equal(batch.arm,arm);
      if(suffix)assert.equal(batch.qwenProtocolSha256,cloneProtocol);
      if(arm.startsWith("ctx"))assert.equal(batch.rankingProtocolSha256,contextProtocol);
      rows.push(...batch.outputs);
    }
    checkComplete(rows,originals);
    queries.push(...rows.map(r=>({...r,arm})));
  }
  const source=[];
  const rows=[];
  let controls;
  try {
    for(const r of refs)source.push({pcm:(await loadPcm(dir,r.low)).samples});
    const sourceMatrix=await syntheticSpeakerMatrix(source);
    const groups=values=>Array.from({length:candidates},(_,i)=>values.slice(i*texts,(i+1)*texts));
    controls=refs.map((r,i)=>({speaker:r.speaker,text:r.text,
      crossText:rankCase(r.speaker,r.text,groups(sourceMatrix[i])).crossText}));
    // Use the existing, bounded scorer. Each query meets all 36 source clips, in two calls.
    const split=originals*texts;
    for(let start=0;start<queries.length;start+=16){
      const current=queries.slice(start,start+16),clips=[];
      const similarities=current.map(()=>[]);
      try{
        for(const q of current)clips.push({pcm:(await loadPcm(dir,q.low)).samples});
        for(const segment of [source.slice(0,split),source.slice(split)]){
          const matrix=await syntheticSpeakerMatrix([...segment,...clips]);
          for(let j=0;j<current.length;j++)similarities[j].push(...matrix[segment.length+j].slice(0,segment.length));
        }
        for(const [j,q] of current.entries())rows.push({arm:q.arm,speaker:q.speaker,text:q.text,
          sha256:q.low.sha256,...rankCase(q.speaker,q.text,groups(similarities[j]))});
      }finally{for(const clip of clips)clip.pcm.fill(0);}
    }
  }finally{for(const clip of source)clip.pcm.fill(0);}
  const arms=Object.fromEntries(design.renditions.map(arm=>[arm,summarizeCases(rows.filter(r=>r.arm===arm))]));
  function paired(two,six){
    const a=rows.filter(r=>r.arm===two),b=rows.filter(r=>r.arm===six);
    function delta(key){
      let gained=0,lost=0;
      for(const [i,r] of a.entries()){
        assert.equal(refKey(b[i]),refKey(r));
        gained+=Number(r[key].rank!==1 && b[i][key].rank===1);
        lost+=Number(r[key].rank===1 && b[i][key].rank!==1);
      }
      return {firstChange:gained-lost,gained,lost,meanMarginChange:arms[six][key].meanMargin-arms[two][key].meanMargin};
    }
    return {two,six,sameText:delta("sameText"),crossText:delta("crossText")};
  }
  const result={version:1,protocolSha256,sourceProtocolSha256:input.protocolSha256,candidates:design.candidates,
    scope:design.interpretation,evaluator:evaluationModels.speakerVerification??evaluationModels,
    sourceControl:{first:controls.filter(r=>r.crossText.rank===1).length,cases:controls.length,rows:controls},
    inputs:refs.map(r=>({speaker:r.speaker,text:r.text,sha256:r.low.sha256})),
    arms,paired:[paired("qwentwo","qwen"),paired("ctxtwo","ctxsix"),paired("two","candidate")],rows};
  const report=new URL("voice-qwen-expanded-ranking.json",reportDir),raw=JSON.stringify(result,null,2)+"\n";
  try{await writeFile(report,raw,{flag:"wx"});}
  catch(error){if(error.code!=="EEXIST")throw error;assert.equal(await readFile(report,"utf8"),raw);}
  console.log(JSON.stringify({controls:result.sourceControl.first,arms:result.arms,paired:result.paired}));
}

if(process.argv[1] && import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  const [action,id]=process.argv.slice(2);
  assert.equal(process.argv.length,4);
  assert.ok(["render","score"].includes(action));
  const dir=await trialDir(id);
  await (action==="render"?renderReferences(dir):score(dir));
}
