import assert from "node:assert/strict";
import test from "node:test";
import {comparisonWave} from "../../scripts/voice_listening_comparison.mjs";
import {allCosines,strictReadingWin,expansionGate,lexicalSummary} from "../../scripts/benchmark_voice_head_to_head.mjs";

const asr={words:16,errors:2,deletions:0,lostNegations:0};
const arm=(first,matched,edits={})=>({first,cases:4,meanMatched:matched,wav2vec:{...asr},whisper:{...asr,...edits}});

test("the pilot expansion rule and the strict top-rank win answer different questions",()=>{
  const two=arm(3,.30),short=arm(2,.29),long=arm(3,.45);
  assert.equal(expansionGate({two,qwentwo:short,qwen:long}).eligible,true);
  assert.equal(strictReadingWin(two,long,4).accepted,false);
  const deleted=arm(4,.48,{deletions:1});
  assert.equal(strictReadingWin(two,deleted,4).accepted,false);
  assert.equal(expansionGate({two,qwentwo:short,qwen:deleted}).eligible,false);
  assert.equal(strictReadingWin(two,arm(4,.5),4).accepted,true);
});
test("wrong-source labels retain published ordering even when the target is in the middle",()=>{
  const out=allCosines({matched:.37,wrong:[.2,.4,.3]},1,["A","B","C","D"]);
  assert.deepEqual(out.map(x=>[x.voice,x.cosine]),[["A",.2],["B",.37],["C",.4],["D",.3]]);
});
test("word presence and a fully exact transcript distinguish extra words",()=>{
  const row={words:5,errors:1,substitutions:0,deletions:0,insertions:1,lostNegation:false,polarityEdits:[]};
  const res=lexicalSummary([row,{...row,errors:0,insertions:0}]);
  assert.equal(res.errors,1);assert.equal(res.clipsWithAllTargetWords,2);assert.equal(res.exactClips,1);
});
test("five-system audio retains every ordered segment and four complete pauses",()=>{
  const len=3600,gap=15600;
  const clips=[.3,.12,.2,.04,.1].map((gain,i)=>({sampleRate:24000,samples:Float32Array.from({length:len+i},
    (_,j)=>gain*Math.sin((j+1)/17))}));
  const {wav,gains}=comparisonWave(clips);
  assert.equal(gains.length,5);
  let pos=0;
  for(const [i,c] of clips.entries()){
    assert.ok(wav.readInt16LE(44+2*(pos+20))>0);
    pos+=c.samples.length;
    if(i!==4){assert.equal(wav.subarray(44+2*pos,44+2*(pos+gap)).some(Boolean),false);pos+=gap;}
  }
  assert.equal(wav.readUInt32LE(40),2*pos);
});
