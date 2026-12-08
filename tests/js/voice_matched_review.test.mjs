import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import {gate} from "../../scripts/benchmark_voice_matched_review.mjs";

const protocol=JSON.parse(await readFile(new URL("../../docs/research/voice-matched-condition-protocol.json",import.meta.url)));
function example() {
  const cases=[];
  const wins={baseline:0,candidate:0};
  for (const kind of ["baseline","candidate"]) for (let i=0;i<12;i++) {
    const positive=i<8 || (kind==="candidate" && i===9);
    if (positive) wins[kind]++;
    cases.push({kind,speaker:Math.floor(i/4),margin:positive?0.1:-0.1});
  }
  return {crossText:{cases,summary:{baseline:{trials:12,rankedFirst:wins.baseline,meanMargin:0.10},
    candidate:{trials:12,rankedFirst:wins.candidate,meanMargin:0.15}}}};
}
test("acceptance requires coverage, cross-text improvement, both families and word preservation", () => {
  const A={errors:2,lostNegations:0};
  const accuracy={baseline:A,candidate:{...A}};
  const metrics=example();
  assert.equal(gate(protocol,metrics,accuracy).accepted,true);
  for (const key of ["errors","lostNegations"]) {
    const altered={...accuracy,candidate:{...A,[key]:A[key]+1}};
    assert.equal(gate(protocol,metrics,altered).accepted,false);
  }
  for (const [key,value] of [["trials",11],["rankedFirst",8],["meanMargin",0.119]]) {
    const copy=structuredClone(metrics);copy.crossText.summary.candidate[key]=value;
    assert.equal(gate(protocol,copy,accuracy).accepted,false);
  }
  const loss=structuredClone(metrics);
  loss.crossText.cases.find(r=>r.kind==="candidate" && r.speaker===0).margin=-0.1;
  assert.equal(gate(protocol,loss,accuracy).criteria.bothFamilies,false);
});
