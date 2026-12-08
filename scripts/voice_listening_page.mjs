// Assemble a self-contained listening page from public synthetic study fixtures.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {constants} from "node:fs";
import {mkdtemp, open, readFile, realpath, rename, rmdir, unlink, writeFile} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, loadPcm, readJson, root, specification, studyHash, trialDir} from "./benchmark_voice_browser_fixtures.mjs";
import {resample} from "./benchmark_voice_lab.mjs";
import {comparisonWave} from "./voice_listening_comparison.mjs";

const study = specification("preference");
const baseline = ["reference", "two", "candidate"];
const wordStages = {
  repair: {arms:{repairtwo:"ctxtwo",repairsix:"ctxsix"}, report:"voice-qwen-repair-evaluation.json",
    protocol:"voice-qwen-repair-protocol.json", protocolInput:"repairProtocol", protocolHash:"repairProtocolSha256",
    decisions:"word-repair-decisions.json", decisionsInput:"repairDecisions"},
  bounded: {arms:{boundedtwo:"ctxtwo",boundedsix:"ctxsix"}, report:"voice-qwen-bounded-evaluation.json",
    protocol:"voice-qwen-bounded-repair-protocol.json", protocolInput:"boundedProtocol", protocolHash:"boundedRepairProtocolSha256",
    decisions:"bounded-word-decisions.json", decisionsInput:"boundedDecisions"}
};
const labels = {reference:"Source voice", two:"OpenVoice · two readings", candidate:"OpenVoice · experimental six readings",
  qwentwo:"Qwen · two readings", qwen:"Qwen · six readings", ctxtwo:"Qwen · two readings with context", ctxsix:"Qwen · six readings with context",
  repairtwo:"Qwen · two readings, one retry allowed", repairsix:"Qwen · six readings, one retry allowed",
  boundedtwo:"Qwen · two readings, up to four attempts", boundedsix:"Qwen · six readings, up to four attempts"};
const wordAddress = "0/3";
const key = row => row.speaker + "/" + row.text;
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const gap = 15600;
const research = path.join(root,"docs/research");
const output = path.join(root,".care4/voice-evaluation");

async function readBounded(filename, maxBytes) {
  assert.equal(await realpath(filename),filename);
  const handle = await open(filename,constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size > 0 && stat.size <= maxBytes);
    return await handle.readFile();
  } finally { await handle.close(); }
}

export function extractWave(wav,start,stop) {
  assert.ok(Number.isSafeInteger(start) && Number.isSafeInteger(stop) && start >= 0 && stop > start && 44 + 2*stop <= wav.length);
  assert.equal(wav.toString("ascii",0,4),"RIFF");
  assert.equal(wav.readUInt32LE(4), wav.length-8);
  assert.equal(wav.toString("ascii",8,16),"WAVEfmt ");
  assert.equal(wav.readUInt32LE(16),16);
  assert.equal(wav.readUInt16LE(20),1);
  assert.equal(wav.readUInt16LE(22),1);
  assert.equal(wav.readUInt32LE(24),24000);
  assert.equal(wav.readUInt32LE(28),48000);
  assert.equal(wav.readUInt16LE(32),2);
  assert.equal(wav.readUInt16LE(34),16);
  assert.equal(wav.toString("ascii",36,40),"data");
  assert.equal(wav.readUInt32LE(40),wav.length-44);
  const audio = Buffer.concat([wav.subarray(0,44),wav.subarray(44+2*start,44+2*stop)]);
  audio.writeUInt32LE(audio.length-8,4);
  audio.writeUInt32LE(audio.length-44,40);
  return audio;
}

async function checkedSource(dir,arm,highRecord,lowSha) {
  const high = await loadPcm(dir,highRecord);
  assert.equal(high.sampleRate,24000);
  const low = resample({samples:high.samples.slice(),sampleRate:24000});
  const bytes = Buffer.alloc(low.length*4);
  for (let i=0;i<low.length;i++) bytes.writeFloatLE(low[i],4*i);
  assert.equal(digest(bytes),lowSha,"24 kHz source must reproduce the scored 16 kHz audio");
  return {arm,highSha:highRecord.sha256,lowSha,samples:high.samples,sampleRate:24000};
}

async function checkedClip(dir,speaker,text,arm,frames,highSha,lowSha) {
  const stem = arm === "reference" ? "ref" : arm;
  return checkedSource(dir,arm,{name:`preference-${stem}-${speaker}-${text}-24.f32`,sampleRate:24000,samples:frames,sha256:highSha},lowSha);
}

async function baselineCases(dir) {
  const record = JSON.parse(await readBounded(path.join(research,"voice-paired-preference-evaluation.json"),2*1024*1024));
  assert.equal(record.protocolSha256,studyHash("preference"));
  assert.deepEqual(record.speakers,study.speakers);
  assert.deepEqual(record.sentences,study.sentences.map(s=>s.text));
  const cases = new Map();
  for (const arm of baseline) {
    const manifest = await readJson(dir,arm==="reference"?"preference-stimuli.json":`preference-${arm}.json`);
    assert.equal(manifest.protocolSha256,record.protocolSha256);
    const items = arm==="reference"?manifest.reference:manifest.outputs;
    assert.equal(items.length,16);
    for (const item of items) {
      const {speaker,text} = item;
      assert.ok(study.speakers[speaker] && study.sentences[text]);
      const score = record.arms[arm].hashes.find(v=>key(v)===key(item));
      assert.equal(item.low.sha256,score.pcm16kSha256);
      const clip = await checkedClip(dir,speaker,text,arm,item.high.samples,item.high.sha256,score.pcm16kSha256);
      if (!cases.has(key(item))) cases.set(key(item),{speaker,text,clips:new Map()});
      const clips = cases.get(key(item)).clips;
      assert.ok(!clips.has(arm));
      clips.set(arm,clip);
    }
  }
  assert.equal(cases.size,16);
  return cases;
}

async function addStage(dir,cases,stage) {
  assert.ok(["pilot","full","context"].includes(stage));
  const report = JSON.parse(await readBounded(path.join(research,`voice-qwen-head-to-head-${stage}.json`),4*1024*1024));
  assert.equal(report.stage,stage);
  assert.equal(report.protocols.panel,studyHash("preference"));
  const {manifestPath,...manifest} = report.listening;
  const order = [...baseline,...(stage==="context"?["ctxtwo","ctxsix"]:["qwentwo","qwen"])];
  assert.deepEqual(manifest.order,order);
  assert.equal(manifest.gapFrames,gap);
  assert.equal(manifest.encoding,"RIFF PCM16 24000 Hz mono");
  assert.equal(manifest.files.length,stage==="pilot"?4:16);
  assert.equal(new Set(manifest.files.map(key)).size,manifest.files.length);
  const folder = path.basename(path.dirname(manifestPath));
  assert.match(folder,new RegExp("^four-systems-"+stage+"-[A-Za-z0-9]{6}$","u"));
  assert.equal(manifestPath,`.care4/voice-evaluation/${folder}/manifest.json`);
  const diskManifest = JSON.parse(await readBounded(path.join(root,manifestPath),512*1024));
  assert.deepEqual(diskManifest,manifest);
  for (const item of manifest.files) {
    const {speaker,text,parts} = item;
    const current = cases.get(key(item));
    assert.ok(current);
    assert.equal(item.sentence,study.sentences[text].text);
    assert.equal(item.source,study.speakers[speaker]);
    assert.equal(item.path,`.care4/voice-evaluation/${folder}/source-${speaker}-sentence-${text}.wav`);
    assert.deepEqual(parts.map(p=>p.arm),order);
    const wav = await readBounded(path.join(root,item.path),10*1024*1024);
    assert.equal(digest(wav),item.sha256);
    let frame = 0;
    const checked = [];
    for (const part of parts) {
      assert.equal(part.startFrame,frame);
      const segment=extractWave(wav,frame,part.stopFrame);
      assert.equal(digest(segment.subarray(44)),part.pcm16leSha256);
      const arm=part.arm;
      const lowSha = arm==="reference"?current.clips.get(arm).lowSha:report.rows[arm].find(r=>key(r)===key(item)).pcm16kSha256;
      let clip = current.clips.get(arm);
      if (clip) {
        assert.equal(clip.highSha,part.sourcePcm24kSha256);
        assert.equal(clip.lowSha,lowSha);
        assert.equal(clip.samples.length,part.stopFrame-frame);
      } else {
        clip = await checkedClip(dir,speaker,text,arm,part.stopFrame-frame,part.sourcePcm24kSha256,lowSha);
        current.clips.set(arm,clip);
      }
      checked.push(clip);
      frame = part.stopFrame+gap;
    }
    assert.equal(wav.length,44+2*(frame-gap));
    const reproduced = comparisonWave(checked);
    assert.equal(reproduced.seconds,item.seconds);
    assert.deepEqual(reproduced.gains,parts.map(p=>p.linearGain));
    assert.equal(digest(reproduced.wav),item.sha256,"Source clips must reproduce the entire published WAV, including silence");
  }
}

function indexComplete(rows,speakers) {
  const texts = study.sentences.length;
  assert.equal(rows.length,speakers*texts);
  const lookup = new Map(rows.map(row=>[key(row),row]));
  assert.equal(lookup.size,rows.length);
  for (let speaker=0;speaker<speakers;speaker++) {
    for (let text=0;text<texts;text++) {
      const row = lookup.get(key({speaker,text}));
      assert.ok(row && row.speaker===speaker && row.text===text);
    }
  }
  return lookup;
}

async function boundManifest(dir,report,input,name) {
  const binding = report.inputs[input];
  assert.equal(binding.name,name);
  const bytes = await readBounded(path.join(dir,name),512*1024);
  assert.equal(digest(bytes),binding.sha256,`Assessment must match ${name}`);
  return JSON.parse(bytes);
}

async function bindAssessedClip(dir,record,score,stem,arm,existing) {
  assert.equal(record.high.name,stem+"-24.f32");
  assert.equal(record.low.name,stem+"-16.f32");
  assert.equal(record.high.sampleRate,24000);
  assert.equal(record.low.sampleRate,16000);
  assert.equal(record.high.sha256,score.pcm24kSha256);
  assert.equal(record.low.sha256,score.pcm16kSha256);
  const low = await loadPcm(dir,record.low);
  low.samples.fill(0);
  if (!existing) return checkedSource(dir,arm,record.high,record.low.sha256);
  assert.equal(existing.highSha,record.high.sha256);
  assert.equal(existing.lowSha,record.low.sha256);
  assert.equal(existing.samples.length,record.high.samples);
  return {...existing,arm};
}

async function rejectedWordExample(dir,decisions,report) {
  const seed = 73003;
  const trial = indexComplete(decisions.arms.boundedsix,4).get(wordAddress);
  const scoring = indexComplete(report.decisions.boundedsix,4).get(wordAddress);
  assert.equal(trial.selectedSeed,scoring.selectedSeed);
  assert.notEqual(trial.selectedSeed,seed);
  const retry = trial.candidates.find(item=>item.seed===seed);
  const result = scoring.candidates.find(item=>item.seed===seed);
  assert.equal(retry.reason,"retry-has-no-fewer-errors");
  assert.equal(retry.reason,result.reason);
  const {speaker,text,...transcript} = retry.transcript;
  assert.equal(key({speaker,text}),wordAddress);
  assert.equal(key(retry.output),wordAddress);
  assert.deepEqual(transcript,result.transcript);
  assert.equal(result.output.pcm24kName,retry.output.high.name);
  assert.equal(result.output.pcm16kName,retry.output.low.name);
  const clip = await bindAssessedClip(dir,retry.output,result.output,"preference-repairsix-0-3","rejected");
  return {...clip,label:"Qwen · six readings, rejected first retry"};
}

async function addWordChecked(dir,cases,stage) {
  const method = wordStages[stage];
  const report = JSON.parse(await readBounded(path.join(research,method.report),4*1024*1024));
  assert.equal(report.version,1);
  assert.equal(report.panel,"preference");
  assert.equal(report.sourceProtocolSha256,studyHash("preference"));
  assert.deepEqual(report.candidates.fourCandidate,study.speakers);
  const protocols = {contextProtocol:"voice-qwen-ranking-protocol.json", expandedProtocol:"voice-qwen-expanded-ranking-protocol.json"};
  for (const [input,name] of Object.entries(protocols)) {
    await boundManifest(research,report,input,name);
    assert.equal(report[input+"Sha256"],report.inputs[input].sha256);
  }
  await boundManifest(research,report,method.protocolInput,method.protocol);
  assert.equal(report[method.protocolHash],report.inputs[method.protocolInput].sha256);
  await boundManifest(research,report,"contextReport","voice-qwen-head-to-head-context.json");
  await boundManifest(research,report,"expandedReport","voice-qwen-expanded-ranking.json");
  await boundManifest(research,report,"whisperReport","voice-whisper-independent-evaluation.json");
  const source = await boundManifest(dir,report,"stimuli","preference-stimuli.json");
  const expanded = await boundManifest(dir,report,"expandedStimuli","expanded-stimuli.json");
  const decisions = await boundManifest(dir,report,method.decisionsInput,method.decisions);
  assert.equal(decisions[method.protocolHash],report[method.protocolHash]);
  const sources = indexComplete([...source.reference,...expanded.reference],9);
  const scores = indexComplete(report.references,9);
  for (const [address,record] of sources) {
    const {speaker,text} = record;
    const stem = `${speaker<4?"preference":"expanded"}-ref-${speaker}-${text}`;
    const clip = await bindAssessedClip(dir,record,scores.get(address),stem,"reference",cases.get(address)?.clips.get("reference"));
    if (speaker>=4) clip.samples.fill(0);
  }
  for (const [input,name] of Object.entries({two:"preference-two.json",candidate:"preference-candidate.json",
    ctxtwo:"preference-ctxtwo-full.json",ctxsix:"preference-ctxsix-full.json"})) {
    const original = await boundManifest(dir,report,input,name);
    const items = indexComplete(original.outputs,4);
    const scored = indexComplete(report.rows[input],4);
    for (const [address,record] of items) {
      const existing = cases.get(address).clips.get(input);
      assert.ok(existing,"Include the context assessment before the word-checked assessment");
      await bindAssessedClip(dir,record,scored.get(address),`preference-${input}-${record.speaker}-${record.text}`,input,existing);
    }
  }
  for (const [arm,original] of Object.entries(method.arms)) {
    const manifest = await boundManifest(dir,report,arm,`preference-${arm}-full.json`);
    assert.equal(manifest.arm,arm);
    assert.equal(manifest.protocolSha256,report.sourceProtocolSha256);
    assert.equal(manifest.rankingProtocolSha256,report.contextProtocolSha256);
    assert.equal(manifest[method.protocolHash],report[method.protocolHash]);
    const items = indexComplete(manifest.outputs,4);
    const scored = indexComplete(report.rows[arm],4);
    const choices = indexComplete(decisions.arms[arm],4);
    for (const [address,record] of items) {
      const clips = cases.get(address).clips;
      const choice = choices.get(address);
      const originalStem = `preference-${original}-${record.speaker}-${record.text}`;
      const suffix = `-${record.speaker}-${record.text}`;
      const prior = original==="ctxtwo"?"repairtwo":"repairsix";
      const score = scored.get(address);
      let allowedArms;
      if (stage==="bounded") {
        assert.deepEqual(record,choice.selected);
        allowedArms = choice.selectedSeed===choice.originalSeed?[original]:[prior,`${arm}second`,`${arm}third`];
      } else {
        assert.ok(["original","alternate"].includes(choice.selected));
        assert.deepEqual(record,choice[choice.selected]);
        allowedArms = [choice.selected==="original"?original:arm];
      }
      const stem = allowedArms.map(rendition=>`preference-${rendition}${suffix}`).find(name=>record.high.name===name+"-24.f32");
      assert.ok(stem,"Selected audio must use its registered case filename");
      const clip = await bindAssessedClip(dir,record,score,stem,arm,stem===originalStem?clips.get(original):null);
      clips.set(arm,clip);
    }
  }
  if (stage==="bounded") return rejectedWordExample(dir,decisions,report);
}

export function packageCase(row) {
  const clips = Object.keys(labels).filter(arm=>row.clips.has(arm)).map(arm=>row.clips.get(arm));
  const {wav,gains} = comparisonWave(clips);
  let frame = 0;
  const encoded = new Map();
  const versions = clips.map((clip,index)=>{
    const end = frame+clip.samples.length;
    const audio = extractWave(wav,frame,end);
    frame = end+gap;
    const pcm16 = digest(audio.subarray(44));
    const previous = encoded.get(pcm16);
    if (!previous) encoded.set(pcm16,clip.arm);
    return {arm:clip.arm,label:labels[clip.arm],source24k:clip.highSha,score16k:clip.lowSha,pcm16,
      frames:clip.samples.length,linearGain:gains[index],...(previous?{audioFrom:previous}:{audio:audio.toString("base64")})};
  });
  return {speaker:row.speaker,text:row.text,versions};
}

function combinedComparison(row,clips) {
  const {wav,gains,seconds} = comparisonWave(clips);
  let frame = 0;
  const parts = clips.map((clip,i)=>{
    const startFrame = frame;
    const stopFrame = frame+clip.samples.length;
    const part = extractWave(wav,startFrame,stopFrame);
    frame = stopFrame+gap;
    return {arm:clip.arm,label:clip.label??labels[clip.arm],startFrame,stopFrame,gain:gains[i],source24k:clip.highSha,score16k:clip.lowSha,
      pcm16:digest(part.subarray(44))};
  });
  assert.equal(wav.length,44+2*(frame-gap));
  return {wav,seconds,parts,speaker:study.speakers[row.speaker],text:study.sentences[row.text].text};
}

export function rankingComparison(row) {
  const latest = row.clips.has("boundedsix")?"bounded":"repair";
  return combinedComparison(row,[...baseline,...Object.keys(wordStages[latest].arms)].map(arm=>row.clips.get(arm)));
}

export function wordComparison(row,rejected) {
  const retained = row.clips.get("boundedsix");
  assert.equal(rejected.arm,"rejected");
  assert.notEqual(rejected.highSha,retained.highSha);
  assert.notEqual(rejected.lowSha,retained.lowSha);
  return combinedComparison(row,[row.clips.get("reference"),{...retained,label:"Qwen · six readings, retained"},rejected]);
}

async function writeArtifact(name,data) {
  const tmp = await mkdtemp(path.join(output,".listening-page-"));
  const draft = path.join(tmp,name);
  const final = path.join(output,name);
  try {
    await writeFile(draft,data,{flag:"wx",mode:0o600});
    await rename(draft,final);
  } finally {
    await unlink(draft).catch(e=>{if(e.code!=="ENOENT") throw e;});
    await rmdir(tmp);
  }
  return final;
}

async function main() {
  const [id,...stages] = process.argv.slice(2);
  assert.equal(new Set(stages).size,stages.length);
  const wordChecked = stages.includes("repair");
  const bounded = stages.includes("bounded");
  if (wordChecked) assert.ok(stages.includes("full") && stages.includes("context"),"Include full and context with repair");
  if (bounded) assert.ok(wordChecked,"Include repair with bounded");
  const dir = await trialDir(id);
  await checkedDir(output);
  const cases = await baselineCases(dir);
  let rejected;
  for (const stage of stages) {
    if (stage==="bounded") rejected = await addWordChecked(dir,cases,stage);
    else if (stage==="repair") await addWordChecked(dir,cases,stage);
    else await addStage(dir,cases,stage);
  }
  const packed = [...cases.values()].sort((a,b)=>a.speaker-b.speaker||a.text-b.text).map(packageCase);
  if (wordChecked) assert.ok(packed.every(row=>row.versions.length===(bounded?11:9)));
  const data = {speakers:study.speakers,sentences:study.sentences.map(v=>v.text),cases:packed};
  const template = await readFile(new URL("./voice_listening_page.html",import.meta.url),"utf8");
  const marker = "<!--SYNTHETIC_STUDY_DATA-->";
  assert.equal(template.split(marker).length,2);
  const controls = template.match(/<script id="controls">([\s\S]*?)<\/script>/u);
  assert.ok(controls);
  const scriptHash = createHash("sha256").update(controls[1]).digest("base64");
  const html = template.replace("APP_DIGEST",scriptHash)
    .replace(marker,()=>JSON.stringify(data).replaceAll("<","\\u003c"));
  const comparisons = [];
  if (wordChecked) comparisons.push(["voice-ranking-comparison.wav",rankingComparison(cases.get("3/1"))]);
  if (bounded) comparisons.push(["voice-word-comparison.wav",wordComparison(cases.get(wordAddress),rejected)]);
  for (const [name,{wav,...comparison}] of comparisons) {
    const file = await writeArtifact(name,wav);
    console.log(JSON.stringify({file,sha256:digest(wav),...comparison}));
  }
  const file = await writeArtifact("voice-comparison.html",html);
  console.log(JSON.stringify({file,bytes:Buffer.byteLength(html),cases:packed.length,
    clips:packed.reduce((n,c)=>n+c.versions.length,0),stages,sha256:digest(html)}));
}
if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(e=>{console.error(e.message);process.exitCode=1;});
}
