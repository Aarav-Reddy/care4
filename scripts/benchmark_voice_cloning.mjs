// Synthetic enrollment and different test sentences. All waveforms stay in memory.
import assert from "node:assert/strict";
import path from "node:path";
import {mkdtemp, writeFile, realpath} from "node:fs/promises";
import {fileURLToPath} from "node:url";
import {createKokoroFixture} from "./benchmark_voice_transfer.mjs";
import {createVoiceLabModel, ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {createToneConverter} from "./voice_neural_tone.mjs";
import {describe, distances, resample, wordErrors} from "./benchmark_voice_lab.mjs";
import smoke from "./voice_smoke_worker.js";

const prompts = {
  soundcheck:"ðə lˈɑːst tˈɑːsk nˈidz mˈɔː kˈɛə.",
  soundcheck2:"plˈiz ˈɑːsk fɔː mˈɔː tˈIm ˈɑːftə klˈɑːs.",
};
const sentences = [
  ["Please bring the blue blanket.", "plˈiz bɹˈɪŋ ðə blˈu blˈæŋkɪt."],
  ["I cannot take the last cup.", "I kˈænɒt tˈAk ðə lˈɑːst kˈʌp."],
  ["Please wait by the garden door.", "plˈiz wˈAt bI ðə ɡˈɑːdən dˈɔː."],
];
const copy = a => ({samples:a.samples.slice(), sampleRate:a.sampleRate});
const name = ["Kokoro Isabella", "Kitten mixture 0.81, minus three semitones"];
const settings = {mix:0.81, pitchSemitones:-3};

// This switch is exclusive to the synthetic fixture runner. No live input can enter it.
async function saveListeningExample(clips) {
  const parent = fileURLToPath(new URL("../.care4/tmp", import.meta.url));
  assert.equal(await realpath(parent), parent);
  const dir = await mkdtemp(path.join(parent, "voice-listening-"));
  const silence = 14400;
  const frames = clips.reduce((n,c) => n+c.samples.length, 0) + silence*(clips.length-1);
  const wav = Buffer.alloc(44+2*frames);
  wav.write("RIFF",0); wav.writeUInt32LE(wav.length-8,4); wav.write("WAVEfmt ",8);
  wav.writeUInt32LE(16,16); wav.writeUInt16LE(1,20); wav.writeUInt16LE(1,22);
  wav.writeUInt32LE(24000,24); wav.writeUInt32LE(48000,28); wav.writeUInt16LE(2,32);
  wav.writeUInt16LE(16,34); wav.write("data",36); wav.writeUInt32LE(frames*2,40);
  let offset = 44;
  for (const clip of clips) {
    assert.equal(clip.sampleRate,24000);
    for (const sample of clip.samples) { wav.writeInt16LE(Math.round(32767*Math.max(-1,Math.min(1,sample))),offset); offset+=2; }
    offset+=2*silence;
  }
  const output = path.join(dir,"synthetic-comparison.wav");
  await writeFile(output,wav,{mode:0o600,flag:"wx"});
  return output;
}

async function main() {
  const options = process.argv.slice(2);
  assert.ok(!options.length || (options.length === 1 && options[0] === "--listening-example"));
  let example;
  const kokoro = await createKokoroFixture();
  const lab = await createVoiceLabModel();
  const refs = [[], []];
  const converters = [];
  const endToEnd = [];
  const tasks = [];
  const rows = [];
  try {
    for (const [promptId, text] of Object.entries(ENROLLMENT_PROMPTS)) {
      refs[0].push({promptId, ...await kokoro.render(prompts[promptId])});
      refs[1].push({promptId, ...await lab.renderPublicText(text,settings)});
    }
    for (const group of refs) {
      // The direct converter comparison holds the source utterance constant across speakers.
      converters.push(await createToneConverter(group));
      endToEnd.push(await lab.fitReadings(group,{analysis:true,synthesis:true}));
    }
    for (const [text, phones] of sentences) {
      const targets = [await kokoro.render(phones), await lab.renderPublicText(text,settings)];
      const stock = await lab.renderPublicText(text,{mix:0});
      const converted = [];
      try {
        for (const engine of converters) converted.push(await engine.convert(stock));
        for (let i = 0; i < 2; i++) {
          const ownTarget = resample(copy(targets[i]));
          const goal = describe(ownTarget);
          const {profile} = endToEnd[i];
          const full = profile ? await lab.synthesizeText(profile,text) : null;
          const row = {voice:name[i],text};
          tasks.push({pcm:ownTarget, row, field:"reference", text});
          row.reference = {};
          try {
            if (options.length && !example && full) {
              example = {voice:name[i],text,order:["reference","stock","full"],
                path:await saveListeningExample([targets[i],stock,full])};
            }
            for (const [field, audio] of Object.entries({stock, matched:converted[i], swapped:converted[1-i], full})) {
              if (!audio) { row[field] = null; continue; }
              const pcm = resample(copy(audio));
              row[field] = distances(goal,describe(pcm));
              tasks.push({pcm,row,field,text});
            }
          } finally { full?.samples.fill(0); }
          rows.push(row);
        }
      } finally { for (const audio of [...targets,...converted,stock]) audio.samples.fill(0); }
    }
    const files = ["model-1.bin","model-2.bin","model-3.bin"].map(part =>
      [part,path.join(smoke.assets,"wav2vec2-base-960h","q4-"+part)]);
    await smoke.withWorker("asr-worker.js",files,async send => {
      for (const {pcm,row,field,text} of tasks) {
        const result = await send({samples:pcm,sampleRate:16000});
        row[field].asr = wordErrors(text,result?.text || "");
      }
    });
    const summary = {};
    for (const field of ["reference","stock","matched","swapped","full"]) {
      const scored = rows.map(r=>r[field]).filter(Boolean);
      const average = key => {
        const finite = scored.map(r=>r[key]).filter(Number.isFinite);
        return finite.length ? finite.reduce((a,b)=>a+b,0)/finite.length : null;
      };
      summary[field] = {clips:scored.length,envelopeDb:average("envelopeDb"),pitchSemitones:average("pitchSemitones"),
        contourSemitones:average("contourSemitones"),durationMs:average("durationMs"),
        words:scored.reduce((n,r)=>n+r.asr.words,0),wordErrors:scored.reduce((n,r)=>n+r.asr.errors,0)};
    }
    assert.equal(rows.length,6);
    console.log(JSON.stringify({type:"synthetic only",example,enrollments:endToEnd.map((r,i)=>({voice:name[i],
      profile:Boolean(r.profile),analysis:r.analysis})),summary,
      matchedBeatsSwappedSpectral:rows.filter(r=>r.matched.envelopeDb<r.swapped.envelopeDb).length, rows},null,2));
  } finally {
    for (const a of refs.flat()) a.samples.fill(0);
    for (const task of tasks) task.pcm.fill(0);
    for (const e of converters) e.close();
    for (const fit of endToEnd) if (fit.profile) lab.revoke(fit.profile);
    await lab.close();
    await kokoro.close();
  }
}

main().catch(error => { console.error("Synthetic clone benchmark failed.", error.message); process.exitCode = 1; });
