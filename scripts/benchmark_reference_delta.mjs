// Only synthetic benchmark programs import this helper. It has no application route.
import assert from "node:assert/strict";
import {execFile} from "node:child_process";
import {fileURLToPath} from "node:url";

const python = fileURLToPath(new URL("../.care4/voice-models/reference-runtime/bin/python",import.meta.url));
const script = fileURLToPath(new URL("./benchmark_voice_matched_condition.py",import.meta.url));

export function packTrial(targets,matched,dry) {
  assert.ok(Array.isArray(targets) && Array.isArray(matched) && Array.isArray(dry));
  assert.ok(targets.length>=3 && targets.length<=6 && matched.length===targets.length && dry.length>=1 && dry.length<=8);
  const header=Buffer.alloc(8);
  header.writeUInt32LE(targets.length);
  header.writeUInt32LE(dry.length,4);
  const chunks=[header];
  try {
    for (const group of [targets,matched,dry]) {
      for (const {samples,sampleRate} of group) {
        const maxSeconds=group===targets?6:15;
        assert.ok(Number.isInteger(sampleRate) && sampleRate>=8000 && sampleRate<=48000);
        assert.ok(samples instanceof Float32Array && samples.length>=sampleRate/8 && samples.length<=maxSeconds*sampleRate);
        assert.ok(samples.every(x=>Number.isFinite(x) && Math.abs(x)<=1.00001));
        const body=Buffer.alloc(8+samples.length*4);
        body.writeUInt32LE(sampleRate);
        body.writeUInt32LE(samples.length,4);
        for (let i=0;i<samples.length;i++) body.writeFloatLE(samples[i],8+4*i);
        chunks.push(body);
      }
    }
    return Buffer.concat(chunks);
  } finally {for (const chunk of chunks) chunk.fill(0);}
}

export async function convertMatchedTrial(targetTakes,matchedDryTakes,heldOutDry) {
  const input=packTrial(targetTakes,matchedDryTakes,heldOutDry);
  let output;
  try {
    output=await new Promise((resolve,reject)=>{
      const child=execFile(python,["-I","-B",script,"--synthetic-matched-trial"],{
        encoding:"buffer",timeout:240000,killSignal:"SIGKILL",maxBuffer:26*1024*1024,
        env:{OMP_NUM_THREADS:"2",OPENBLAS_NUM_THREADS:"1",HF_HUB_OFFLINE:"1",HF_HUB_DISABLE_TELEMETRY:"1"},
      },(err,stdout)=>err?reject(new Error("Synthetic matched-reference trial failed")):resolve(stdout));
      child.stdin.on("error",reject);
      child.stdin.end(input);
    });
    const metaSize=output.readUInt32LE(0);
    assert.ok(metaSize>0 && metaSize<1024);
    const fit=JSON.parse(output.subarray(4,4+metaSize).toString("ascii"));
    assert.ok(fit.pairs===targetTakes.length && Number.isFinite(fit.gain) && fit.gain>=0 && fit.gain<=0.5);
    const baseline=[],candidate=[];
    let offset=4+metaSize;
    for (let i=0;i<heldOutDry.length;i++) {
      for (const arm of [baseline,candidate]) {
        const sampleRate=output.readUInt32LE(offset), n=output.readUInt32LE(offset+4);
        offset+=8;
        assert.ok(sampleRate===24000 && n>0 && n<=16*sampleRate && offset+n*4<=output.length);
        const samples=Float32Array.from({length:n},(_,j)=>output.readFloatLE(offset+j*4));
        assert.ok(samples.every(x=>Number.isFinite(x)&&Math.abs(x)<=1.00001));
        arm.push({sampleRate,samples});
        offset+=4*n;
      }
    }
    assert.equal(offset,output.length);
    return {baseline,candidate,fit};
  } finally {input.fill(0);output?.fill(0);}
}
