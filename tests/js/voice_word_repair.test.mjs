import assert from "node:assert/strict";
import test from "node:test";
import {comparePracticeWords, preservePracticeWords} from "../../scripts/voice_word_repair.mjs";

const pcm = (seconds=1) => ({sampleRate:24000, samples:new Float32Array(seconds * 24000).fill(0.5)});
const ready = () => true;
const unwanted = () => { throw Error("Unexpected call"); };

test("word alignment counts moved, missing, substituted and added negation", () => {
  assert.deepEqual(comparePracticeWords("Please do not go.", "please do not go"), {errors:0,negativeEdits:0,words:4});
  for (const [expected,heard] of [["stay here","do not stay here"], ["never go","go"], ["can't go","can go"],
    ["I do not eat and drink","I do eat and do not drink"], ["do not go","do never go"]]) {
    assert.ok(comparePracticeWords(expected,heard).negativeEdits > 0);
  }
});

test("a passing, unavailable or overlength first clip uses one render", async () => {
  for (const heard of ["stay here",null]) {
    const original=pcm();
    assert.equal(await preservePracticeWords("Stay here.", original, unwanted, () => heard, ready), original);
    assert.equal(original.samples[0], 0.5);
  }
  const long=pcm(13);
  assert.equal(await preservePracticeWords("Stay.", long, unwanted, unwanted, ready), long);
});

test("only a better second pass survives, with aligned negative words protected", async () => {
  const text="Do not set the cup down.";
  for (const [a,b,takeSecond] of [
    ["do not sit the cup down","do not set the cup down",true],
    ["do not sit a cub down","do set the cup down",false],
    ["do set the cup down","do not set a cup down",true],
    ["do not sit the cup down","do not sit the cup down",false],
    ["do not sit the cup down",null,false],
  ]) {
    const original=pcm(), alternate=pcm();
    let retries=0;
    const chosen=await preservePracticeWords(text,original,() => {retries++; return alternate;},
      audio => audio === original ? a : b,ready);
    assert.equal(retries,1);
    assert.equal(chosen,takeSecond ? alternate : original);
    assert.equal(chosen.samples[0],0.5);
    assert.ok((takeSecond ? original : alternate).samples.every(x => x===0));
  }
});

test("mid-request withdrawal and recognition errors release both sample buffers", async () => {
  for (const revoke of [true,false]) {
    const original=pcm(), alternate=pcm();
    let active=true;
    await assert.rejects(preservePracticeWords("Please stay.",original,()=>alternate,
      audio => {
        if (audio===original) return "please say";
        if (!revoke) throw Error("Recognition unavailable");
        active=false;
        return "please stay";
      },()=>active),revoke ? /revoked/ : /unavailable/);
    assert.ok([original,alternate].every(a=>a.samples.every(x=>x===0)));
  }
});
