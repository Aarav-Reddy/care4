// Summarize fixed synthetic arms. No input WAV or model output is used to set thresholds.
import assert from "node:assert/strict";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {trialDir,readJson,specification,studyHash,saveJson} from "./benchmark_voice_browser_fixtures.mjs";
import {evaluationModels} from "./benchmark_voice_enrollment.mjs";
import {listeningSamples,verdict} from "./benchmark_voice_browser_trial.mjs";

const mean=a=>a.length?a.reduce((v,n)=>v+n,0)/a.length:null;
const median=a=>{if(!a.length)return null;const b=a.toSorted((x,y)=>x-y);return (b[Math.floor((b.length-1)/2)]+b[Math.floor(b.length/2)])/2;};
const item=(rows,r)=>rows.find(x=>x.speaker===r.speaker&&x.text===r.text);
export function compareArms(before,after){
  const pairs=[];
  for(const p of after.similarity.cases){
    const b=item(before.similarity.cases,p),aw=item(after.rows,p),bw=item(before.rows,p);
    if(!b || !aw || !bw)continue;
    pairs.push({speaker:p.speaker,text:p.text,
      crossTextOwnGain:p.crossText.matched-b.crossText.matched,crossTextMarginGain:p.crossText.margin-b.crossText.margin,
      crossTextFirstChange:Number(p.crossText.rank===1)-Number(b.crossText.rank===1),
      sameTextOwnGain:p.sameText.matched-b.sameText.matched,sameTextMarginGain:p.sameText.margin-b.sameText.margin,
      recognizedWordErrorChange:aw.errors-bw.errors,substitutionChange:aw.substitutions-bw.substitutions,
      deletionChange:aw.deletions-bw.deletions,insertionChange:aw.insertions-bw.insertions,
      newMeaningLosses:aw.lostMeaningMarkers.filter(w=>!bw.lostMeaningMarkers.includes(w)),
      lostNegation:aw.lostNegation,firstHeard:bw.heard,secondHeard:aw.heard});
  }
  const summaries=group=>{
    const own=group.map(r=>r.crossTextOwnGain);
    return {paired:group.length,wins:own.filter(x=>x>0).length,ties:own.filter(x=>x===0).length,meanOwnGain:mean(own),
      medianOwnGain:median(own),meanMarginGain:mean(group.map(r=>r.crossTextMarginGain)),
      crossTextFirstChange:group.reduce((s,r)=>s+r.crossTextFirstChange,0),
      meanSameTextOwnGain:mean(group.map(r=>r.sameTextOwnGain)),meanSameTextMarginGain:mean(group.map(r=>r.sameTextMarginGain)),
      wordErrorChange:group.reduce((s,r)=>s+r.recognizedWordErrorChange,0),
      gainedWordErrors:group.filter(r=>r.recognizedWordErrorChange>0).length,
      newMeaningLossCount:group.reduce((s,r)=>s+r.newMeaningLosses.length,0)};
  };
  return {overall:summaries(pairs),bySpeaker:[...new Set(pairs.map(r=>r.speaker))].map(s=>({speaker:s,...summaries(pairs.filter(r=>r.speaker===s))})),pairs};
}
export function preferenceGate(before,after){
  const result=compareArms(before,after),a=result.overall,t=specification("preference").gates;
  const criteria={completePaired:a.paired===t.completePaired,pairedWins:a.wins>=t.minimumWins,
    speakerConsistency:result.bySpeaker.filter(r=>r.meanOwnGain>0).length>=t.positiveMeanSpeakers,
    externalKokoro:result.bySpeaker.some(r=>r.speaker===0&&r.meanOwnGain>0),
    magnitude:a.meanOwnGain!==null&&a.meanOwnGain>=t.minMeanGain,
    rank:a.crossTextFirstChange>=0,margin:a.meanMarginGain!==null&&a.meanMarginGain>=0,
    words:after.accuracy.errors<=before.accuracy.errors,negativeWords:after.accuracy.lostNegations===0};
  return {accepted:Object.values(criteria).every(Boolean),criteria,...result};
}
function formantGate(panel,arms){
  const change=compareArms(arms.candidate,arms.warp),s=change.overall;
  const criteria={complete:s.paired===12,rank:s.crossTextFirstChange>=0,words:s.wordErrorChange<=0,
    newMeaning:s.newMeaningLossCount===0,negation:arms.warp.accuracy.lostNegations===0};
  if(panel==="confirmation"){
    criteria.addition=s.crossTextFirstChange>0||(s.meanMarginGain!==null&&s.meanMarginGain>0);
    criteria.originalBaselines=verdict(panel,arms,"warp").accepted;
  }
  return {accepted:Object.values(criteria).every(Boolean),criteria,change};
}
async function getArms(dir,panel,list){
  return Object.fromEntries(await Promise.all(list.map(async key=>[key,await readJson(dir,panel+"-"+key+"-score.json")])));
}
async function subsetStimuli(dir){
  const previous=await readJson(dir,"preference-stimuli.json");
  assert.equal(previous.protocolSha256,studyHash("preference"));
  await saveJson(dir,"confirmation-stimuli.json",{panel:"confirmation",version:1,protocolSha256:studyHash("confirmation"),
    clips:previous.clips.filter(r=>r.speaker<3),reference:previous.reference.filter(r=>r.speaker<3)});
}
async function subsetOutputs(dir){
  for(const k of ["two","candidate"]){
    const arm=await readJson(dir,"preference-"+k+".json");
    await saveJson(dir,"confirmation-"+k+".json",{...arm,panel:"confirmation",protocolSha256:studyHash("confirmation"),
      fits:arm.fits.filter(r=>r.speaker<3),outputs:arm.outputs.filter(r=>r.speaker<3),failures:(arm.failures??[]).filter(r=>r.speaker<3)});
  }
}
async function main(){
  assert.equal(process.argv.length,4);
  const [action,id]=process.argv.slice(2),dir=await trialDir(id);
  let result;
  if(action==="preference"){
    const arms=await getArms(dir,"preference",["reference","two","candidate"]);
    result={protocolSha256:studyHash("preference"),metric:evaluationModels.speakerVerification,
      limits:["These are synthetic voices and machine similarity measurements. No human listeners rated the clips.",
        "Kokoro bf_isabella is the same independent-generator control across panels. The four test sentences are new.",
        "The two output systems share Kitten synthesis. Three of the four source presets use Kitten.",
        "The word-repair candidate uses Wav2Vec2 when choosing between renditions. Its word error check shares those weights."],
      speakers:specification("preference").speakers,sentences:specification("preference").sentences.map(x=>x.text),
      gate:preferenceGate(arms.two,arms.candidate),arms};
    try {result.listening=await readJson(dir,"preference-listening.json");}
    catch(e){if(e.code!=="ENOENT")throw e;}
    try {result.diagnosticListening=await readJson(dir,"preference-diagnostic.json");}
    catch(e){if(e.code!=="ENOENT")throw e;}
  }else if(action==="listening"){
    result={selection:"First text and first two sources by fixed panel order, requested after aggregate scoring.",
      examples:await listeningSamples(dir,"preference")};
    await saveJson(dir,"preference-listening.json",result);
  }else if(action==="diagnostic"){
    const arms=await getArms(dir,"preference",["two","candidate"]);
    const row=compareArms(arms.two,arms.candidate).pairs.find(r=>r.speaker===1&&r.text===1);
    assert.equal(row.crossTextFirstChange,-1);
    result={selection:"Diagnostic. Selected after scoring because the original profile ranked first and the candidate ranked second.",
      case:row,examples:await listeningSamples(dir,"preference",true)};
    await saveJson(dir,"preference-diagnostic.json",result);
  }else if(action==="formant"){
    const old=await getArms(dir,"historical",["candidate","warp"]),initial=formantGate("historical",old);
    result={protocolSha256:studyHash("confirmation"),historical:{gate:initial,arms:old},
      interpretation:"Positive-control vowel shifts establish the warp can run. The speech results below show whether it changed or improved these sources.",
      confirmationControl:"The Kokoro enrollment is shared with the historical panel. All four confirmation statements are new.",
      confirmation:null,accepted:false};
    if(initial.accepted){
      const arms=await getArms(dir,"confirmation",["reference","two","six","candidate","warp"]);
      result.confirmation={gate:formantGate("confirmation",arms),arms};
      result.accepted=result.confirmation.gate.accepted;
    }
  }else if(action==="stage-one"){
    const arms=await getArms(dir,"historical",["candidate","warp"]);result=formantGate("historical",arms);
  }else if(["confirmation-stimuli","confirmation-outputs"].includes(action)){
    const arms=await getArms(dir,"historical",["candidate","warp"]);
    assert.equal(formantGate("historical",arms).accepted,true);
    return action==="confirmation-stimuli"?subsetStimuli(dir):subsetOutputs(dir);
  }else throw new Error("Invalid fixed sub-study.");
  console.log(JSON.stringify(result,null,2));
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  main().catch(e=>{console.error("Paired synthetic review failed.",e.message);process.exitCode=1;});
}
