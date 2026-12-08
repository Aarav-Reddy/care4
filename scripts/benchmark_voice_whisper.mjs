// Independent word assessment on existing fixed public PCM. It cannot enroll or train a voice.
import assert from "node:assert/strict";
import {execFile} from "node:child_process";
import {mkdtemp,rm} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {root,trialDir,readJson,checkedDir,loadPcm,specification} from "./benchmark_voice_browser_fixtures.mjs";
import {packMetricInputs} from "./benchmark_voice_enrollment.mjs";
import {alignedWords} from "./benchmark_voice_browser_trial.mjs";

const numbers=["zero","one","two","three","four","five","six","seven","eight","nine","ten","eleven","twelve","thirteen",
  "fourteen","fifteen","sixteen","seventeen","eighteen","nineteen"];
const tens=["","","twenty","thirty","forty","fifty","sixty","seventy","eighty","ninety"];
function numeral(s){
  const value=Number(s);
  if(value<numbers.length)return numbers[value];
  if(value<100)return tens[Math.floor(value/10)]+(value%10?" "+numbers[value%10]:"");
  return [...s].map(x=>numbers[Number(x)]).join(" ");
}
export function normalizeWhisperWords(raw){
  return raw.toLowerCase().replaceAll("’","'").replace(/\b\d+\b/gu,numeral)
    .replace(/\bdon't\b/gu,"do not").replace(/\bcan't\b/gu,"can not").replace(/\bwon't\b/gu,"will not");
}
export async function decodeWhisperClips(clips,{wordTimestamps=false}={}){
  assert.equal(typeof wordTimestamps,"boolean");
  const temp=await mkdtemp(path.join(await checkedDir(path.join(root,".care4/tmp")),"whisper-offline-"));
  const payload=packMetricInputs(clips);
  try{
    const response=await new Promise((resolve,reject)=>{
      const python=process.env.CARE4_BENCHMARK_WHISPER_PYTHON??"/opt/anaconda3/bin/python";
      assert.ok(path.isAbsolute(python));
      const mode=wordTimestamps?"--synthetic-english-timestamps":"--synthetic-english";
      const child=execFile(python,["-I","-B",path.join(root,"scripts/benchmark_whisper_words.py"),mode],{
        timeout:480000,maxBuffer:256*1024,killSignal:"SIGKILL",env:{OMP_NUM_THREADS:"2",OPENBLAS_NUM_THREADS:"1",NUMBA_DISABLE_JIT:"1",
          NUMBA_CACHE_DIR:temp,TIKTOKEN_CACHE_DIR:temp,HF_HOME:temp,TORCH_HOME:temp,XDG_CACHE_HOME:temp,
          HF_HUB_OFFLINE:"1",HF_HUB_DISABLE_TELEMETRY:"1",MPLCONFIGDIR:temp,TMPDIR:temp}
      },(err,stdout,stderr)=>{if(err)reject(new Error("Local Whisper failed: "+String(stderr).slice(-1400)));else resolve(stdout);});
      child.stdin.on("error",reject);child.stdin.end(payload);
    });
    const result=JSON.parse(response);
    assert.equal(result.transcripts.length,clips.length);
    if(wordTimestamps)assert.equal(result.wordTimestamps.length,clips.length);
    return result;
  }finally{payload.fill(0);await rm(temp,{recursive:true,force:false});}
}
export async function whisperRows(dir,name,entries){
  const spec=specification(name),clips=[];
  try{
    for(const r of entries){
      const a=await loadPcm(dir,r.low);
      clips.push({pcm:a.samples});
      assert.equal(a.sampleRate,16000);
    }
    const out=await decodeWhisperClips(clips);
    const results=entries.map(({kind,speaker,text,low},i)=>{
      const item=spec.sentences[text],raw=out.transcripts[i],normalized=normalizeWhisperWords(raw);
      return {kind,speaker,text,sha256:low.sha256,expected:item.text,raw,...alignedWords(item.text,normalized,item.meaning,item.negation)};
    });
    return {runtime:out.runtime,torch:out.torch,results};
  }finally{for(const c of clips)c.pcm.fill(0);}
}
export async function whisperPanel(dir,name,kinds,pilot=false){
  const spec=specification(name),stimuli=await readJson(dir,name+"-stimuli.json");
  const entries=[];
  for(const kind of kinds){
    let outputs;
    if(kind==="reference")outputs=stimuli.reference;
    else {
      const originalQwen=["qwen","qwentwo"].includes(kind);
      const suffix=originalQwen?"-pilot":["ctxsix","ctxtwo"].includes(kind)?"-full":"";
      outputs=(await readJson(dir,name+"-"+kind+suffix+".json")).outputs;
      if(originalQwen&&!pilot)outputs=outputs.concat((await readJson(dir,name+"-"+kind+"-extension.json")).outputs);
    }
    entries.push(...outputs.filter(r=>!pilot||r.speaker<=1&&r.text<=1).map(r=>({...r,kind})));
  }
  const {runtime,torch,results}=await whisperRows(dir,name,entries);
  const summary={};
  for(const k of kinds){
    const rows=results.filter(r=>r.kind===k),sum=key=>rows.reduce((s,r)=>s+r[key],0);
    const planned=pilot?4:spec.speakers.length*spec.sentences.length;
    summary[k]={clips:rows.length,planned,missingClips:planned-rows.length,words:sum("words"),errors:sum("errors"),substitutions:sum("substitutions"),deletions:sum("deletions"),
      insertions:sum("insertions"),negationLosses:rows.filter(r=>r.lostNegation).length,
      polarityEdits:rows.reduce((s,r)=>s+r.polarityEdits.length,0),missingMarkers:rows.reduce((s,r)=>s+r.lostMeaningMarkers.length,0)};
  }
  return {panel:name,pilot,kinds,sourceCount:pilot?2:spec.speakers.length,textCount:pilot?2:spec.sentences.length,
    runtime,torch,summary,results};
}
async function main(){
  const [id,mode]=process.argv.slice(2);assert.ok(mode===undefined||mode==="--qwen-pilot");
  const dir=await trialDir(id);
  const panels=mode?[await whisperPanel(dir,"preference",["reference","two","candidate","qwentwo","qwen"],true)]:[];
  if(!mode){
    for(const [name,kinds] of [["historical",["reference","two","six","candidate"]],["fresh",["reference","two","six","candidate"]],
      ["preference",["reference","two","candidate"]]]){
      panels.push(await whisperPanel(dir,name,kinds));
      process.stderr.write("Whisper completed "+name+" synthetic clips.\n");
    }
  }
  console.log(JSON.stringify({model:"OpenAI Whisper tiny.en",sha256:"d3dd57d32accea0b295c96e26691aa14d8822fac7d9d27d5dc00b4ca2826dd03",
    source:"https://github.com/openai/whisper",weightsIndex:"https://github.com/openai/whisper/blob/main/whisper/__init__.py",
    independent:"Frozen English ASR, never used to fit or select a rendition. This is a machine transcript, not a human listening panel.",
    decode:"CPU FP32. Explicit English, zero temperature, no initial prompt, no cross-utterance context. Only hash-checked 16 kHz mono PCM.",
    normalize:"Case-insensitive word edits. Normalize apostrophes, integer digits, and don't/can't/won't to their spoken words. Preserve raw output.",panels},null,2));
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  main().catch(err=>{console.error(err.message);process.exitCode=1;});
}
