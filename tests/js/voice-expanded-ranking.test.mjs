import assert from "node:assert/strict";
import test from "node:test";
import {rankCase,summarizeCases} from "../../scripts/benchmark_qwen_expanded_ranking.mjs";

function matrix() {
  return Array.from({length:9},()=>Array(4).fill(-0.5));
}

function close(actual,expected) {
  assert.ok(Math.abs(actual-expected)<1e-12,`Expected ${expected}; received ${actual}`);
}

test("one strictly better impostor and two equal impostors put the target fourth",()=>{
  const scores=matrix();
  const target=3;
  for(const speaker of [target,1,6]) scores[speaker].fill(0.4);
  scores[8].fill(0.5);
  const result=rankCase(target,0,scores);
  for(const ranking of [result.sameText,result.crossText]) {
    assert.equal(ranking.rank,4);
    assert.equal(ranking.nearest,8);
    close(ranking.matched,0.4);
    close(ranking.margin,-0.1);
  }
});

test("the held-out query sentence is excluded from every cross-text candidate mean",()=>{
  const scores=matrix();
  const target=2,query=1;
  scores[target]=[0.5,0.9,0.6,0.7];
  scores[0]=[0.64,-0.8,0.65,0.66];
  scores[8]=[-0.1,0.95,-0.2,-0.3];
  const result=rankCase(target,query,scores);
  assert.equal(result.sameText.nearest,8);
  assert.equal(result.sameText.rank,2);
  close(result.sameText.matched,0.9);
  close(result.sameText.margin,-0.05);
  assert.equal(result.crossText.nearest,0);
  assert.equal(result.crossText.rank,2);
  close(result.crossText.matched,0.6);
  close(result.crossText.margin,-0.05);
});

test("nearest impostor follows its score when the candidate indices change",()=>{
  const scores=matrix();
  scores[1].fill(0.8);
  scores[7].fill(0.7);
  scores[3].fill(0.65);
  for(const expected of [7,0]) {
    if(expected===0) [scores[0],scores[7]]=[scores[7],scores[0]];
    const result=rankCase(1,2,scores);
    for(const ranking of [result.sameText,result.crossText]) {
      assert.equal(ranking.nearest,expected);
      assert.equal(ranking.rank,1);
      close(ranking.margin,0.1);
    }
  }
});

test("each distinct queried sentence contributes once to counts and mean margins",()=>{
  const rows=[];
  for(const [speaker,text] of [[0,0],[0,1],[0,2],[1,3]]) {
    const scores=matrix();
    const other=speaker===0?1:0;
    scores[speaker].fill(speaker===0?0.75:0.2);
    scores[other].fill(0.5);
    scores[speaker][text]=speaker===0?0.25:0.9;
    rows.push({speaker,text,...rankCase(speaker,text,scores)});
  }
  const summary=summarizeCases(rows);
  assert.equal(summary.cases,4);
  assert.equal(summary.crossText.first,3);
  assert.equal(summary.sameText.first,1);
  close(summary.crossText.meanMargin,(3*0.25-0.3)/4);
  close(summary.sameText.meanMargin,(0.4-3*0.25)/4);
  assert.deepEqual(summary.bySpeaker.filter(s=>s.cases).map(({speaker,cases,sameFirst,crossFirst})=>
    ({speaker,cases,sameFirst,crossFirst})),[
    {speaker:0,cases:3,sameFirst:0,crossFirst:3},
    {speaker:1,cases:1,sameFirst:1,crossFirst:0},
  ]);
});
