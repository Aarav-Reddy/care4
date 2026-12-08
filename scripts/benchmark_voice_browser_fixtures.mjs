// Fixed public synthetic sources only. No caller-supplied audio or filenames.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {open, realpath, mkdtemp, readFile, writeFile, readdir, unlink, rmdir} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath,pathToFileURL} from "node:url";
import {createHeldOutKittenFixture} from "./benchmark_voice_accent.mjs";
import {createKokoroFixture} from "./benchmark_voice_transfer.mjs";
import {enrollmentPhones} from "./benchmark_voice_enrollment.mjs";
import {createVoiceLabModel,ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {EXTRA_ENROLLMENT_PROMPTS} from "./voice_enrollment.mjs";
import {basePracticePhones} from "./voice_lab_text.mjs";
import {capturePublicFixture} from "./benchmark_voice_capture.mjs";
import {resample} from "./benchmark_voice_lab.mjs";

export const root=fileURLToPath(new URL("../",import.meta.url));
export const enrollment={...ENROLLMENT_PROMPTS,...EXTRA_ENROLLMENT_PROMPTS};
const protocolBytes=await readFile(new URL("../docs/research/voice-browser-trial-protocol.json",import.meta.url));
export const protocol=JSON.parse(protocolBytes), protocolHash=hash(protocolBytes);
const confirmationBytes=await readFile(new URL("../docs/research/voice-formant-confirmation-protocol.json",import.meta.url));
const confirmation=JSON.parse(confirmationBytes);
const preferenceBytes=await readFile(new URL("../docs/research/voice-paired-preference-protocol.json",import.meta.url));
const preference=JSON.parse(preferenceBytes);
assert.equal(hash(confirmationBytes),preference.sentencesSourceSha256);
export function specification(panel){
  if (panel==="preference") return {...preference,sentences:confirmation.sentences};
  return panel==="confirmation"?confirmation:protocol.panels[panel];
}
export function studyHash(panel){
  if (panel==="preference") return hash(preferenceBytes);
  return panel==="confirmation"?hash(confirmationBytes):protocolHash;
}
function hash(data){return createHash("sha256").update(data).digest("hex");}
export async function checkedDir(dir){
  assert.equal(await realpath(dir),dir);
  return dir;
}
export async function trialDir(id) {
  assert.match(id,/^browser-trial-[A-Za-z0-9]{6}$/u);
  return checkedDir(path.join(root,".care4/tmp",id));
}
export async function saveJson(dir,name,value,{verifyExisting=false}={}){
  assert.match(name,/^[a-z0-9-]+\.json$/u);
  const bytes=JSON.stringify(value,null,2)+"\n";
  try{await writeFile(path.join(dir,name),bytes,{flag:"wx",mode:0o600});}
  catch(error){
    if(!verifyExisting||error.code!=="EEXIST")throw error;
    await readJson(dir,name,hash(bytes));
  }
}
const validItem=/^(?:(?:historical|fresh|confirmation|preference)-(?:enroll|ref|two|six|candidate|qwen|qwentwo|ctxtwo|ctxsix|warp)-[0-3]-[0-5]|expanded-ref-[4-8]-[0-3]|preference-(?:repair(?:two|six)|bounded(?:two|six)(?:second|third))-[0-3]-[0-3])-(?:16|24)\.f32$/u;
async function clearTrial(id){
  const dir=await trialDir(id),entries=await readdir(dir,{withFileTypes:true});
  assert.ok(entries.length>0 && entries.length<=1000);
  const manifest=/^(?:historical|fresh|confirmation|preference)-(?:stimuli|listening|diagnostic|(?:reference|two|six|candidate|qwen|qwentwo|ctxtwo|ctxsix|warp)(?:-(?:pilot|extension|full))?(?:-score)?)\.json$/u;
  const extraManifest=/^(?:expanded-stimuli|(?:word-repair|bounded-word)-(?:attempt|decisions)|preference-(?:repair|bounded)(?:two|six)-full)\.json$/u;
  for(const entry of entries)assert.ok(entry.isFile() && (validItem.test(entry.name)||manifest.test(entry.name)||extraManifest.test(entry.name)));
  for(const entry of entries)await unlink(path.join(dir,entry.name));
  await rmdir(dir);
  console.log("Removed "+entries.length+" bounded synthetic trial files.");
}
export async function savePcm(dir,name,pcm,sampleRate,{verifyExisting=false}={}){
  assert.match(name,validItem);
  assert.ok([16000,24000].includes(sampleRate) && pcm instanceof Float32Array);
  assert.ok(pcm.length>=0.25*sampleRate && pcm.length<=15*sampleRate && pcm.every(x=>Number.isFinite(x)&&Math.abs(x)<=1.001));
  const bytes=Buffer.alloc(pcm.length*4);
  for(let i=0;i<pcm.length;i++)bytes.writeFloatLE(pcm[i],i*4);
  const record={name,sampleRate,samples:pcm.length,sha256:hash(bytes)};
  try{
    try{await writeFile(path.join(dir,name),bytes,{flag:"wx",mode:0o600});}
    catch(error){
      if(!verifyExisting||error.code!=="EEXIST")throw error;
      (await loadPcm(dir,record)).samples.fill(0);
    }
    return record;
  } finally {bytes.fill(0);}
}
export async function loadPcm(dir,record){
  assert.match(record.name,validItem);
  assert.ok([16000,24000].includes(record.sampleRate)&&Number.isInteger(record.samples)&&record.samples>=4000&&record.samples<=record.sampleRate*15);
  const handle=await open(path.join(dir,record.name),constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
  try{
    const stat=await handle.stat();assert.ok(stat.isFile()&&stat.size===4*record.samples);
    const buf=await handle.readFile();
    try{
      assert.equal(hash(buf),record.sha256);
      const samples=new Float32Array(record.samples);
      for(let i=0;i<samples.length;i++)samples[i]=buf.readFloatLE(i*4);
      return {sampleRate:record.sampleRate,samples};
    } finally {buf.fill(0);}
  } finally{await handle.close();}
}
export async function readJson(dir,name,sha256){
  assert.match(name,/^[a-z0-9-]+\.json$/u);
  const file=path.join(dir,name);assert.equal(await realpath(file),file);
  const handle=await open(file,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
  try{
    const stat=await handle.stat();assert.ok(stat.isFile()&&stat.size<=512*1024);
    const bytes=await handle.readFile();
    if(sha256!==undefined)assert.equal(hash(bytes),sha256,"Unexpected synthetic manifest checksum: "+name);
    return JSON.parse(bytes.toString("utf8"));
  }
  finally{await handle.close();}
}
export async function saveRendered(dir,panel,arm,speaker,text,audio,options){
  assert.equal(audio.sampleRate,24000);
  const prefix=[panel,arm,speaker,text].join("-");
  const high=await savePcm(dir,prefix+"-24.f32",audio.samples,24000,options);
  const low=resample({samples:audio.samples.slice(),sampleRate:24000});
  try{return {speaker,text,high,low:await savePcm(dir,prefix+"-16.f32",low,16000,options)};}
  finally{low.fill(0);}
}
function speedChange(audio,factor){
  const output=new Float32Array(Math.floor(audio.samples.length/factor));
  for(let i=0;i<output.length;i++){
    const pos=i*factor,lo=Math.floor(pos),f=pos-lo;
    output[i]=(1-f)*audio.samples[lo]+f*audio.samples[Math.min(lo+1,audio.samples.length-1)];
  }
  audio.samples.fill(0);return {sampleRate:24000,samples:output};
}
async function generate(existing,extraPanel){
  const base=await checkedDir(path.join(root,".care4/tmp"));
  const dir=existing?await trialDir(existing):await mkdtemp(path.join(base,"browser-trial-"));
  process.stdout.write(dir+"\n");
  const kokoro=await createKokoroFixture(),model=await createVoiceLabModel({neuralTone:false,referenceClassifier:false});
  try{
    const panels=existing?[extraPanel]:Object.keys(protocol.panels);
    for(const panel of panels){
      const spec=specification(panel);
      const reference=[],clips=[];
      for(const [speaker,label] of spec.speakers.entries()){
        const preset=label.match(/expr-voice-[0-9]-[mf]/u)?.[0];
        const kitten=preset?await createHeldOutKittenFixture(preset):null;
        async function source(text,phones){
          let a=speaker===0?await kokoro.render(phones):kitten?await kitten(text,"PLAIN.STANDARD.CLEAR",null,0.8,basePracticePhones):
            await model.renderPublicText(text,{mix:0.81,pitchSemitones:-3});
          if(panel==="fresh"&&speaker===3)a=speedChange(a,1.08);
          const peak=a.samples.reduce((p,v)=>Math.max(p,Math.abs(v)),0);assert.ok(peak>0);
          for(let i=0;i<a.samples.length;i++)a.samples[i]*=0.9/peak;
          return a;
        }
        try {
          for(const [n,[id,text]] of Object.entries(enrollment).entries()){
            const a=await source(text,enrollmentPhones[id]);
            try {const pcm=capturePublicFixture(a,48000);
              try{clips.push({speaker,promptId:id,...await savePcm(dir,[panel,"enroll",speaker,n,"16.f32"].join("-"),pcm,16000)});}
              finally{pcm.fill(0);}
            } finally{a.samples.fill(0);}
          }
          for(const [t,item] of spec.sentences.entries()){
            const a=await source(item.text,item.ipa);
            try{reference.push(await saveRendered(dir,panel,"ref",speaker,t,a));}finally{a.samples.fill(0);}
          }
        } finally{if(kitten)await kitten.close();}
      }
      await saveJson(dir,panel+"-stimuli.json",{version:1,protocolSha256:studyHash(panel),panel,clips,reference});
      process.stderr.write("Prepared sealed public "+panel+" fixtures.\n");
    }
  }finally{await model.close();await kokoro.close();}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
  const alternate=["--confirmation","--preference"].includes(process.argv[2])&&process.argv.length===4;
  const cleanup=process.argv[2]==="--cleanup"&&process.argv.length===4;
  assert.ok(process.argv.length===2||alternate||cleanup);
  const operation=cleanup?clearTrial(process.argv[3]):
    generate(alternate?process.argv[3]:null,alternate?process.argv[2].slice(2):null);
  operation.catch(e=>{console.error("Synthetic fixture operation failed.",e.message);process.exitCode=1;});
}
