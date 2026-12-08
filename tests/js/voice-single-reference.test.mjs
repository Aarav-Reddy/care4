import assert from "node:assert/strict";
import test from "node:test";
import {rankSingleReferences} from "../../scripts/benchmark_voice_single_reference.mjs";

test("each different sentence competes separately and ties miss first place", () => {
  const references = [0, 1].flatMap(speaker => [0, 1, 2].map(text => ({speaker, text})));
  const clone = [{speaker:0, text:1}];
  // Same-text values favor the wrong speaker. They must not affect either ranking.
  const matrix = [...Array(6).fill(null), [0.9, -1.0, 0.3, 0.6, 1.0, 0.3]];
  const result = rankSingleReferences(references, clone, matrix, 2, 3);
  assert.deepEqual(result.cases.map(r => [r.referenceSentence, r.rank]), [[0, 1], [2, 2]]);
  assert.deepEqual([result.first, result.total, result.pooledFirst], [1, 2, 1]);
});
