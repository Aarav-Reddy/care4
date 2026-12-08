// Synthetic speaker-conditioning ablation. Never accepts a file, microphone, personal input or network request.
import assert from "node:assert/strict";
import {createVoiceLabModel,ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {EXTRA_ENROLLMENT_PROMPTS} from "./voice_enrollment.mjs";
import {createToneConverter} from "./voice_neural_tone.mjs";
import {createKokoroFixture} from "./benchmark_voice_transfer.mjs";
import {describe,distances,resample} from "./benchmark_voice_lab.mjs";

const enrollment = Object.values({...ENROLLMENT_PROMPTS,...EXTRA_ENROLLMENT_PROMPTS});
const sentences = ["The little clock is near the lamp.","My friend would like the green coat.","Please stay here and keep talking."];
const kokoroPhones = [
  "ðə lˈɑːst tˈɑːsk nˈidz mˈɔː kˈɛə.", "plˈiz ˈɑːsk fɔː mˈɔː tˈIm ˈɑːftə klˈɑːs.",
  "sʌm wɔːm sˈuːp ɪz ɹˈɛdi nˈW.", "kəd ju klˈOz ðə kˈɪtʃən wˈɪndO.",
  "mI ʃˈuːz fˈiːl ɡˈʊd tədˈA.", "wi kæn lˈɪsən tə kwˈIət mjˈuːzɪk.",
  "ðə lˈɪtəl klˈɒk ɪz nˈɪə ðə lˈæmp.", "mI fɹˈɛnd wʊd lˈIk ðə ɡɹˈiːn kˈOt.",
  "plˈiːz stˈA hˈɪə ænd kˈiːp tˈɔːkɪŋ.",
];
const conditions = [
  {id:"two",count:2,pooling:"mean",wrong:false},
  {id:"sixMean",count:6,pooling:"mean",wrong:false},
  {id:"sixConsensus",count:6,pooling:"consensus",wrong:false},
  {id:"oneWrongMean",count:6,pooling:"mean",wrong:true},
  {id:"oneWrongConsensus",count:6,pooling:"consensus",wrong:true},
];
const speakers = [{mix:0.12,pitchSemitones:-3},{mix:0.88,pitchSemitones:3},null];
const mean = xs => xs.reduce((sum,x)=>sum+x,0)/xs.length;

async function main() {
  const lab=await createVoiceLabModel({neuralTone:false,referenceClassifier:false});
  const kokoro=await createKokoroFixture();
  const banks=[], targets=[], dry=[], rows=[];
  try {
    for (const voice of speakers) {
      const refs=[], goals=[];
      banks.push(refs);
      targets.push(goals);
      for (const [index,text] of [...enrollment,...sentences].entries()) {
        const audio=voice ? await lab.renderPublicText(text,voice) : await kokoro.render(kokoroPhones[index]);
        if (index < enrollment.length) refs.push(audio);
        else goals.push(describe(resample(audio)));
      }
    }
    for (const text of sentences) dry.push(await lab.renderPublicText(text,{mix:0.45}));
    for (const condition of conditions) {
      for (let speaker=0; speaker<speakers.length; speaker++) {
        const readings=banks[speaker].slice(0,condition.count);
        // Keep the text correct, replace only the last recording with another synthetic speaker.
        if (condition.wrong) readings[5]=banks[(speaker+1)%speakers.length][5];
        const engine=await createToneConverter(readings,condition.pooling);
        try {
          for (const [sentence,input] of dry.entries()) {
            const output=await engine.convert(input);
            const observed=describe(resample(output));
            const errors=targets.map(goal => distances(goal[sentence],observed).envelopeDb);
            const pitch=distances(targets[speaker][sentence],observed).pitchSemitones;
            const margin=Math.min(...errors.filter((_,i)=>i!==speaker))-errors[speaker];
            rows.push({condition:condition.id,speaker,sentence,targetErrorDb:errors[speaker],pitchErrorSemitones:pitch,
              nextSpeakerMarginDb:margin,ranksTargetFirst:margin>0});
          }
        } finally {await engine.close();}
      }
      process.stderr.write("Finished public reference condition " + condition.id + "\n");
    }
    const summary=Object.fromEntries(conditions.map(({id})=>{
      const subset=rows.filter(r=>r.condition===id);
      return [id,{cases:subset.length,targetErrorDb:mean(subset.map(r=>r.targetErrorDb)),
        pitchErrorSemitones:mean(subset.map(r=>r.pitchErrorSemitones)),nextSpeakerMarginDb:mean(subset.map(r=>r.nextSpeakerMarginDb)),
        targetFirst:subset.filter(r=>r.ranksTargetFirst).length}];
    }));
    assert.equal(rows.length,45);
    const selection = {
      cleanErrorLimitRatio:1.01,
      cleanWithinLimit:summary.sixConsensus.targetErrorDb <= 1.01*summary.sixMean.targetErrorDb,
      contaminatedErrorImproved:summary.oneWrongConsensus.targetErrorDb < summary.oneWrongMean.targetErrorDb,
      contaminatedMarginImproved:summary.oneWrongConsensus.nextSpeakerMarginDb > summary.oneWrongMean.nextSpeakerMarginDb,
    };
    console.log(JSON.stringify({description:"Fixed-source conversion across three synthetic speakers. Lower target error and higher competitor margin are better.",
      speakerNames:["Kitten mix 0.12, -3 semitones","Kitten mix 0.88, +3 semitones","Kokoro Isabella"],sentences,summary,selection,rows},null,2));
  } finally {
    for (const audio of [...banks.flat(),...dry]) audio.samples.fill(0);
    await kokoro.close(); await lab.close();
  }
}
main().catch(error=>{console.error("Reference pooling benchmark failed:",error.message);process.exitCode=1;});
