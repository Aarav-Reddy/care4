import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import test from "node:test";
import {extractWave,packageCase,rankingComparison,wordComparison} from "../../scripts/voice_listening_page.mjs";
import {comparisonWave} from "../../scripts/voice_listening_comparison.mjs";

const arms=["reference","two","candidate","qwentwo","qwen","ctxtwo","ctxsix","repairtwo","repairsix","boundedtwo","boundedsix"];

function makeClip(arm,index){
  return {arm,sampleRate:24000,highSha:"source-"+index,lowSha:"score-"+index,samples:Float32Array.from(
    {length:6000+index*120},(_,frame)=>0.4*(1/(index+1))*Math.sin(frame*0.02)*(frame<2000?0.25:1))};
}

test("each button contains only its scored clip and the exact comparison gain",()=>{
  for(const size of [3,5,7,9,11]){
    const clips=arms.slice(0,size).map(makeClip);
    const {wav,gains}=comparisonWave(clips);
    const result=packageCase({speaker:1,text:2,clips:new Map(clips.map(c=>[c.arm,c]))});
    assert.equal(result.versions.length,size);
    let frame=0;
    for(const [i,v] of result.versions.entries()){
      const play=Buffer.from(v.audio,"base64");
      assert.equal(v.arm,arms[i]);
      assert.equal(v.source24k,clips[i].highSha);
      assert.equal(v.score16k,clips[i].lowSha);
      assert.equal(v.linearGain,gains[i]);
      assert.equal(v.frames,clips[i].samples.length);
      assert.equal(play.readUInt32LE(4),play.length-8);
      assert.equal(play.readUInt32LE(40),2*v.frames);
      assert.equal(play.length,44+2*v.frames);
      assert.deepEqual(play.subarray(44),wav.subarray(44+2*frame,44+2*(frame+v.frames)));
      assert.equal(createHash("sha256").update(play.subarray(44)).digest("hex"),v.pcm16);
      frame+=v.frames+15600;
    }
  }
});

test("a word-checked alias keeps its own label and hashes and reuses the exact original WAV",()=>{
  const clips=arms.slice(0,7).map(makeClip);
  const original=clips.find(clip=>clip.arm==="ctxtwo");
  clips.push({...original,arm:"repairtwo"},makeClip("repairsix",8),{...original,arm:"boundedtwo"},makeClip("boundedsix",10));
  const {versions}=packageCase({speaker:0,text:0,clips:new Map(clips.map(clip=>[clip.arm,clip]))});
  const from=versions.find(clip=>clip.arm==="ctxtwo");
  const checked=versions.find(clip=>clip.arm==="repairtwo");
  const bounded=versions.find(clip=>clip.arm==="boundedtwo");
  const retry=versions.find(clip=>clip.arm==="repairsix");
  assert.equal(checked.audioFrom,from.arm);
  assert.equal(checked.audio,undefined);
  assert.match(checked.label,/one retry/u);
  assert.equal(bounded.audioFrom,from.arm);
  assert.equal(bounded.audio,undefined);
  for(const field of ["pcm16","source24k","score16k","frames","linearGain"]) assert.equal(checked[field],from[field]);
  assert.ok(retry.audio);
  assert.notEqual(retry.pcm16,from.pcm16);
});

test("the standalone WAV uses the fixed sentence and five assessed versions in order",()=>{
  const clips=arms.slice(0,9).map(makeClip);
  const {wav,seconds,parts,text,speaker}=rankingComparison({speaker:3,text:1,clips:new Map(clips.map(clip=>[clip.arm,clip]))});
  assert.equal(speaker,"Kitten expr-voice-4-f");
  assert.equal(text,"Do not open that blue door.");
  assert.deepEqual(parts.map(part=>part.arm),["reference","two","candidate","repairtwo","repairsix"]);
  let frame=0;
  for(const part of parts){
    const source=clips.find(clip=>clip.arm===part.arm);
    assert.equal(part.startFrame,frame);
    assert.equal(part.stopFrame,frame+source.samples.length);
    assert.equal(part.source24k,source.highSha);
    assert.equal(part.score16k,source.lowSha);
    const samples=extractWave(wav,part.startFrame,part.stopFrame).subarray(44);
    assert.equal(part.pcm16,createHash("sha256").update(samples).digest("hex"));
    assert.equal(samples.readInt16LE(5000),Math.round(32767*source.samples[2500]*part.gain));
    frame=part.stopFrame+15600;
    assert.ok(wav.subarray(44+2*part.stopFrame,44+2*frame).every(value=>value===0));
  }
  assert.equal(seconds,(frame-15600)/24000);
  assert.equal(wav.length,44+2*(frame-15600));
});

test("the WAVs use the bounded selections and identify the rejected retry only in the word comparison",()=>{
  const clips=new Map(arms.map(makeClip).map(clip=>[clip.arm,clip]));
  const rank=rankingComparison({speaker:3,text:1,clips});
  assert.deepEqual(rank.parts.map(part=>part.arm),["reference","two","candidate","boundedtwo","boundedsix"]);
  const rejected={...makeClip("rejected",11),label:"Qwen · six readings, rejected first retry"};
  const words=wordComparison({speaker:0,text:3,clips},rejected);
  assert.equal(words.speaker,"Kokoro bf_isabella");
  assert.equal(words.text,"I need water before dinner.");
  assert.deepEqual(words.parts.map(part=>part.arm),["reference","boundedsix","rejected"]);
  assert.match(words.parts[1].label,/retained/u);
  assert.match(words.parts[2].label,/rejected first retry/u);
  assert.notEqual(words.parts[1].pcm16,words.parts[2].pcm16);
  assert.equal(words.parts[2].startFrame,words.parts[1].stopFrame+15600);
  assert.equal(words.seconds,words.parts[2].stopFrame/24000);
  assert.equal(words.wav.length,44+2*words.parts[2].stopFrame);
});

test("invalid frames and malformed headers fail before the page includes the clip",()=>{
  const {wav}=comparisonWave(arms.slice(0,3).map(makeClip));
  for(const [start,stop] of [[-1,1],[0.3,2],[4,4],[9,8],[1,wav.length]]){
    assert.throws(()=>extractWave(wav,start,stop));
  }
  wav.writeUInt32LE(22050,24);
  assert.throws(()=>extractWave(wav,0,100));
});
