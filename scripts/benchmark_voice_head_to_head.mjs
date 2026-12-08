// Compare fixed synthetic renditions. All ranking templates exclude the spoken sentence.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {mkdtemp,readFile,writeFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {root,trialDir,readJson,loadPcm,specification,studyHash,checkedDir} from "./benchmark_voice_browser_fixtures.mjs";
import {scoreQwenStage} from "./benchmark_voice_qwen_trial.mjs";
import {scoreBatch} from "./benchmark_voice_browser_trial.mjs";
import {preferenceGate} from "./benchmark_voice_paired_review.mjs";
import {whisperPanel} from "./benchmark_voice_whisper.mjs";
import {comparisonWave} from "./voice_listening_comparison.mjs";

const panel="preference",spec=specification(panel);
const digest=bytes=>createHash("sha256").update(bytes).digest("hex");
const [originalProtocol,rankingProtocol]=await Promise.all(["voice-qwen-trial-protocol.json","voice-qwen-ranking-protocol.json"]
  .map(name=>readFile(path.join(root,"docs/research",name))));
const protocols={original:digest(originalProtocol),ranking:digest(rankingProtocol),panel:studyHash(panel)};
const common=["two","candidate"];
const modeNames={reference:"Recorded synthetic reference",two:"OpenVoice, two readings",candidate:"OpenVoice, six readings (inverse calibration and word repair)",
  qwentwo:"Qwen, two readings",qwen:"Qwen, six readings",ctxtwo:"Qwen, two readings and two context passages",
  ctxsix:"Qwen, six readings and two context passages"};
const key=r=>r.speaker+"/"+r.text;
const avg=xs=>xs.length?xs.reduce((s,v)=>s+v,0)/xs.length:null;
const index=rows=>{
  const table=new Map(rows.map(r=>[key(r),r]));assert.equal(table.size,rows.length);return table;
};
export function allCosines(rankInfo,speaker,labels){
  assert.ok(rankInfo.wrong.length+1===labels.length);
  let w=0;
  return labels.map((voice,i)=>({voice,sourceIndex:i,cosine:i===speaker?rankInfo.matched:rankInfo.wrong[w++]}));
}
export function lexicalSummary(rows){
  const out={words:0,errors:0,substitutions:0,deletions:0,insertions:0,lostNegations:0,polarityEdits:0,
    exactClips:0,clipsWithAllTargetWords:0};
  for(const r of rows){
    for(const k of ["words","errors","substitutions","deletions","insertions"])out[k]+=r[k];
    out.lostNegations+=Number(r.lostNegation);out.polarityEdits+=r.polarityEdits.length;
    out.exactClips+=Number(r.errors===0);
    out.clipsWithAllTargetWords+=Number(r.substitutions===0&&r.deletions===0);
  }
  return out;
}
export function strictReadingWin(two,six,planned){
  const complete=two.cases===planned&&six.cases===planned;
  const criteria={complete,moreCorrect:six.first>two.first};
  for(const asr of ["wav2vec","whisper"]){
    criteria[asr+"Words"]=six[asr].words===two[asr].words&&six[asr].errors<=two[asr].errors;
    criteria[asr+"Deletions"]=six[asr].deletions<=two[asr].deletions;
    criteria[asr+"Negation"]=six[asr].lostNegations===0;
  }
  return {accepted:Object.values(criteria).every(Boolean),criteria};
}
export function expansionGate(summary){
  const care=summary.two,short=summary.qwentwo,long=summary.qwen;
  const criteria={fourCases:[care,short,long].every(s=>s.cases===4),
    beatsBoth:[care,short].every(s=>long.meanMatched!==null&&s.meanMatched!==null&&long.meanMatched>s.meanMatched)};
  for(const asr of ["wav2vec","whisper"]){
    criteria[asr+"MissingWords"]=long[asr].deletions<=care[asr].deletions;
    criteria[asr+"Negations"]=long[asr].lostNegations<=care[asr].lostNegations;
  }
  return {eligible:Object.values(criteria).every(Boolean),criteria};
}
function summary(rows){
  return {cases:rows.length,first:rows.filter(r=>r.crossText.rank===1).length,
    bothRecognizersSawAllTargetWords:rows.length>0&&rows.every(r=>["wav2vec","whisper"].every(k=>r[k].substitutions===0&&r[k].deletions===0)),
    bothRecognizersExactClips:rows.filter(r=>r.wav2vec.errors===0&&r.whisper.errors===0).length,
    meanMatched:avg(rows.map(r=>r.crossText.matched)),meanMargin:avg(rows.map(r=>r.crossText.margin)),
    sameSentenceFirst:rows.filter(r=>r.sameText.rank===1).length,meanSameSentenceMatched:avg(rows.map(r=>r.sameText.matched)),
    wav2vec:lexicalSummary(rows.map(r=>r.wav2vec)),whisper:lexicalSummary(rows.map(r=>r.whisper))};
}
function detail(arm,cases,score,whisper,output){
  const ranks=index(score.similarity.cases),words=index(score.rows),asr=index(whisper),entries=index(output),acoustic=index(score.acoustic);
  return cases.map(cid=>{
    const r=ranks.get(cid),w=words.get(cid),h=asr.get(cid),clip=entries.get(cid);
    assert.ok(r&&w&&h&&clip,"Missing scored clip in "+arm+" "+cid);
    assert.equal(h.sha256,clip.low.sha256);
    assert.equal(score.hashes.find(s=>key(s)===cid)?.pcm16kSha256,clip.low.sha256);
    const {speaker,text}=r;
    return {speaker,text,source:spec.speakers[speaker],sentence:spec.sentences[text].text,pcm16kSha256:clip.low.sha256,
      crossText:{...r.crossText,byReference:allCosines(r.crossText,speaker,spec.speakers)},
      sameText:{...r.sameText,byReference:allCosines(r.sameText,speaker,spec.speakers)},acoustic:acoustic.get(cid),wav2vec:w,whisper:h};
  });
}
function compare(left,right){
  const a=index(left);
  return right.map(s=>{
    const b=a.get(key(s));
    return {speaker:s.speaker,text:s.text,firstBefore:b.crossText.rank===1,firstAfter:s.crossText.rank===1,
      rankBefore:b.crossText.rank,rankAfter:s.crossText.rank,matchedChange:s.crossText.matched-b.crossText.matched,
      marginChange:s.crossText.margin-b.crossText.margin,...Object.fromEntries(["wav2vec","whisper"].map(k=>[k,{
        wordErrorChange:s[k].errors-b[k].errors,deletionChange:s[k].deletions-b[k].deletions,
        newDeletedTargets:s[k].edits.filter(e=>e.type==="D"&&!b[k].edits.some(x=>x.type==="D"&&x.at===e.at&&x.expected===e.expected)),
        newlyLostNegation:s[k].lostNegation&&!b[k].lostNegation,
        newlyMissingMarkers:s[k].lostMeaningMarkers.filter(x=>!b[k].lostMeaningMarkers.includes(x)),
        before:b[k].heard,after:s[k].heard}]))};
  });
}
async function fivePartFiles(dir,stage,keys,cases,batches){
  const parent=await checkedDir(path.join(root,".care4/voice-evaluation"));
  const dest=await mkdtemp(path.join(parent,"four-systems-"+stage+"-"));
  const lookup=Object.fromEntries(keys.map(k=>[k,index(batches[k])]));
  const files=[];
  for(const cid of cases){
    const clips=[],parts=[];
    let startFrame=0;
    try{
      for(const k of keys){
        const record=lookup[k].get(cid);
        const clip=await loadPcm(dir,record.high);
        assert.equal(clip.sampleRate,24000);clips.push(clip);
        parts.push({arm:k,label:modeNames[k],startFrame,stopFrame:startFrame+clip.samples.length,sourcePcm24kSha256:record.high.sha256});
        startFrame+=clip.samples.length+15600;
      }
      const {wav,gains,seconds}=comparisonWave(clips);
      const {speaker,text}=lookup.reference.get(cid);
      const filename=path.join(dest,"source-"+speaker+"-sentence-"+text+".wav");
      try{
        assert.equal(wav.length,44+2*(startFrame-15600));
        await writeFile(filename,wav,{flag:"wx",mode:0o600});
        files.push({speaker,text,source:spec.speakers[speaker],sentence:spec.sentences[text].text,
          path:path.relative(root,filename),sha256:digest(wav),seconds,
          parts:parts.map((p,i)=>({...p,linearGain:gains[i],
            pcm16leSha256:digest(wav.subarray(44+2*p.startFrame,44+2*p.stopFrame))}))});
      }finally{wav.fill(0);}
    }finally{for(const clip of clips)clip.samples.fill(0);}
  }
  const manifest={encoding:"RIFF PCM16 24000 Hz mono",gapFrames:15600,order:keys,files};
  const manifestPath=path.join(dest,"manifest.json");
  await writeFile(manifestPath,JSON.stringify(manifest,null,2)+"\n",{mode:0o600,flag:"wx"});
  return {manifestPath:path.relative(root,manifestPath),...manifest};
}
async function loadArm(dir,stage,name){
  if(common.includes(name))return readJson(dir,panel+"-"+name+".json");
  const ctx=stage==="context",first=await readJson(dir,[panel,name,ctx?"full":"pilot"].join("-")+".json");
  assert.equal(first.protocolSha256,protocols.panel);
  assert.equal(ctx?first.rankingProtocolSha256:first.qwenProtocolSha256,ctx?protocols.ranking:protocols.original);
  if(stage==="full"){
    const rest=await readJson(dir,[panel,name,"extension"].join("-")+".json");
    assert.equal(rest.qwenProtocolSha256,protocols.original);
    first.outputs=first.outputs.concat(rest.outputs);
  }
  return first;
}
async function main(){
  const [id,stage]=process.argv.slice(2);
  assert.ok(process.argv.length===4&&["pilot","full","context"].includes(stage));
  const dir=await trialDir(id),stimuli=await readJson(dir,panel+"-stimuli.json");
  const pilot=stage==="pilot",context=stage==="context";
  const qarms=context?["ctxtwo","ctxsix"]:["qwentwo","qwen"],arms=[...common,...qarms],order=["reference",...arms];
  const references=stimuli.reference.filter(r=>!pilot||(r.speaker<2&&r.text<2)),cases=references.map(key);
  assert.equal(cases.length,pilot?4:16);
  const batches={reference:stimuli.reference},batchObjects={};
  for(const k of arms){
    batchObjects[k]=await loadArm(dir,stage,k);
    batches[k]=batchObjects[k].outputs;
    if(qarms.includes(k)){
      assert.deepEqual([...index(batches[k]).keys()].sort(),[...cases].sort(),"Incomplete aligned trial");
    }
  }
  const input=JSON.parse(await readFile(path.join(root,"docs/research/voice-whisper-independent-evaluation.json"),"utf8"));
  const control=input.panels.find(p=>p.panel===panel);
  const refWav=await readJson(dir,"preference-reference-score.json");
  const newWhisper=await whisperPanel(dir,panel,qarms,pilot);
  assert.equal(control.runtime,newWhisper.runtime);assert.equal(control.torch,newWhisper.torch);
  const allWhisper=[...control.results,...newWhisper.results];
  let qScores={};
  if(context){
    for(const k of qarms)qScores[k]=await scoreBatch(dir,panel,k,batchObjects[k],stimuli);
  }else qScores=(await scoreQwenStage(dir,stimuli,stage==="full")).scores;
  const allScores={...qScores};
  for(const arm of common)allScores[arm]=await readJson(dir,panel+"-"+arm+"-score.json");
  const rows={},summaries={};
  for(const k of arms){
    rows[k]=detail(k,cases,allScores[k],allWhisper.filter(r=>r.kind===k),batches[k]);
    summaries[k]=summary(rows[k]);
  }
  const bySpeaker=Object.fromEntries(arms.map(k=>[k,spec.speakers.map((voice,speaker)=>({speaker,voice,...summary(rows[k].filter(r=>r.speaker===speaker))})).filter(r=>r.cases)]));
  const pairs={},wins={};
  for(const [a,b] of [["two","candidate"],[qarms[0],qarms[1]],["two",qarms[1]],["candidate",qarms[1]]]){
    const n=a+"To"+b;pairs[n]=compare(rows[a],rows[b]);wins[n]=strictReadingWin(summaries[a],summaries[b],cases.length);
  }
  const originalPilot=context?null:expansionGate(Object.fromEntries(arms.map(k=>[k,summary(rows[k].filter(r=>r.speaker<2&&r.text<2))])));
  let originalFull=null;
  if(stage==="full"){
    originalFull={};
    for(const a of ["two","qwentwo"]){
      const gate=preferenceGate(allScores[a],allScores.qwen);
      const independent=summaries.qwen.whisper.errors<=summaries[a].whisper.errors&&summaries.qwen.whisper.deletions<=summaries[a].whisper.deletions;
      originalFull[a]={passed:gate.accepted&&independent,paired:gate,independentWordAndDeletionCheck:independent};
    }
  }
  const sourceRows=references.map(r=>{const h=allWhisper.find(x=>x.kind==="reference"&&key(x)===key(r));
    assert.equal(h.sha256,r.low.sha256);return {speaker:r.speaker,text:r.text,wav2vec:refWav.rows.find(x=>key(x)===key(r)),whisper:h};});
  const listening=await fivePartFiles(dir,stage,order,cases,batches);
  const result={stage,planned:cases.length,protocols,
    ...(context?{contextPairs:Object.fromEntries(qarms.map(k=>[k,batchObjects[k].contextPairs]))}:{}),
    interpretation:stage==="full"&&!originalPilot.eligible?"Complete user-requested descriptive panel following failed registered pilot expansion rule.":
      context?"Separate preregistered context-selection comparison.":stage==="pilot"?"Four-case feasibility pilot.":"Prequalified extension of the original comparison.",
    openVoice:"The six-reading OpenVoice condition includes inverse calibration and word repair.",
    labels:modeNames,qwenCheckpoint:{publisher:"Qwen/Qwen3-TTS-12Hz-0.6B-Base",revision:"5d83992436eae1d760afd27aff78a71d676296fc",
      implementation:"The compact archive quantizes large talker matrices to 4 bits and large speech-codec matrices to 8 bits. CPU talker and speaker run in BF16; the speech codec runs in FP32."},
    templates:"All four source voices, three different reference texts per source for each clone.",
    recognizes:"Whisper tiny.en supplies the independent transcript. Wav2Vec2 also serves as the OpenVoice word repair selector.",
    originalPilot,originalFull,
    originalDecision:stage==="full"?{pilotQualified:originalPilot.eligible,
      allFullGatesPassed:Object.values(originalFull).every(g=>g.passed),
      accepted:originalPilot.eligible&&Object.values(originalFull).every(g=>g.passed)}:null,
    strictWins:wins,summary:summaries,bySpeaker,pairs,rows,sourceRows,
    referenceRankControl:allScores.two.similarity.referenceControl,listening};
  console.log(JSON.stringify(result,null,2));
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  main().catch(err=>{console.error(err.message);process.exitCode=1;});
}
