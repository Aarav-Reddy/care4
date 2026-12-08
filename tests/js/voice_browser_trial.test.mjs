import assert from "node:assert/strict";
import test from "node:test";
import {alignedWords,summarizeRanks,verdict} from "../../scripts/benchmark_voice_browser_trial.mjs";

test("transcript alignment counts substitutions, deletions and insertions and records polarity",()=>{
  const neg=alignedWords("Do not move my bag.","do move my bed",["not","move","bag"],"not");
  assert.equal(neg.deletions,1);assert.equal(neg.substitutions,1);
  assert.equal(neg.lostNegation,true);assert.deepEqual(neg.lostMeaningMarkers,["not","bag"]);
  assert.deepEqual(neg.edits.map(e=>e.type),["D","S"]);
  const insert=alignedWords("Open the door.","never open the door",["open","door"]);
  assert.equal(insert.insertions,1);assert.equal(insert.errors,1);assert.equal(insert.polarityEdits.length,1);
  assert.equal(alignedWords("Do not, do not.","do not do not",["not"],"not").lostNegation,false);
});
test("different sentence rankings exclude the shared text and count ties as failures",()=>{
  const ref=Array.from({length:16},(_,i)=>({speaker:Math.floor(i/4),text:i%4}));
  const outputs=[{speaker:0,text:0}];
  const matrix=Array.from({length:17},(_,i)=>Array.from({length:17},(_,j)=>i===j?1:0));
  matrix[16][0]=0.99;for(const t of [1,2,3])matrix[16][4+t]=0.8;
  const result=summarizeRanks(ref,outputs,matrix,4,4);
  assert.equal(result.sameText.correct,1);assert.equal(result.crossText.correct,0);
  assert.equal(result.crossText.planned,16);assert.equal(result.crossText.completed,1);
  assert.equal(result.crossText.meanMargin,-0.8000000000000002);
  assert.equal(result.referenceControl.correct,0);
});
test("fresh verdict rejects an aggregate improvement with a new local word loss",()=>{
  const arm=(correct,loss)=>{
    const rows=Array.from({length:16},(_,i)=>({speaker:Math.floor(i/4),text:i%4,errors:0,lostMeaningMarkers:i===2&&loss?["two"]:[]}));
    return {rows,accuracy:{errors:0,words:100,lostNegations:0},similarity:{crossText:{correct},cases:rows.map(r=>({...r,crossText:{margin:1,rank:1}}))}};
  };
  const out=verdict("fresh",{two:arm(8,false),six:arm(9,false),candidate:arm(10,true)});
  assert.equal(out.criteria.twoRetrieval,true);assert.equal(out.criteria.twoMeaning,false);assert.equal(out.accepted,false);
  assert.equal(verdict("fresh",{two:arm(8,false),six:arm(9,false),candidate:arm(10,false)}).accepted,true);
  assert.equal(verdict("fresh",{two:arm(10,false),six:arm(9,false),candidate:arm(10,false)}).accepted,false);
});

test("paired preference depends on different-text similarity, its size, and the independent generator",async()=>{
  const {preferenceGate}=await import("../../scripts/benchmark_voice_paired_review.mjs");
  const points=Array.from({length:16},(_,i)=>({speaker:Math.floor(i/4),text:i%4}));
  function fixture(gains){
    const metric=(d)=>({matched:0.4+d,margin:0.1+d,rank:1});
    return {rows:points.map(r=>({...r,errors:0,substitutions:0,deletions:0,insertions:0,lostMeaningMarkers:[],lostNegation:false,heard:"test"})),
      accuracy:{errors:0,lostNegations:0},similarity:{cases:points.map(r=>({...r,sameText:metric(0.4),crossText:metric(gains[r.speaker])}))}};
  }
  const before=fixture([0,0,0,0]);
  assert.equal(preferenceGate(before,fixture([0.05,0.05,0.05,0])).accepted,true);
  const external=preferenceGate(before,fixture([0,0.05,0.05,0.05]));
  assert.equal(external.criteria.pairedWins,true);assert.equal(external.criteria.externalKokoro,false);
  const small=preferenceGate(before,fixture([0.001,0.001,0.001,0.001]));
  assert.equal(small.criteria.pairedWins,true);assert.equal(small.criteria.magnitude,false);
  assert.equal(small.overall.meanSameTextOwnGain,0);
});

test("independent transcript normalization preserves polarity and dose words",async()=>{
  const {normalizeWhisperWords}=await import("../../scripts/benchmark_voice_whisper.mjs");
  const kept=normalizeWhisperWords("Don’t give me 2 pills.");
  assert.equal(alignedWords("Do not give me two pills.",kept,["not","two","pills"],"not").errors,0);
  const miss=normalizeWhisperWords("Give me 3 pills.");
  const result=alignedWords("Do not give me two pills.",miss,["not","two","pills"],"not");
  assert.equal(result.lostNegation,true);assert.deepEqual(result.lostMeaningMarkers,["not","two"]);
});
