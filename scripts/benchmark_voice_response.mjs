// Same-input ablation for the recording-derived filters. Uses only generated KittenTTS speech.
import assert from "node:assert/strict";
import {createVoiceLabModel, ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {describe,distances,resample} from "./benchmark_voice_lab.mjs";

const sentences = [
  "Please bring the blue cup.", "I would like some warm water.", "Could you open the red door?",
];
const mix = 0.78;

function applyKnownFilter(audio) {
  let smooth = 0;
  for (let i=0; i<audio.samples.length; i++) {
    smooth += 0.16*(audio.samples[i] - smooth);
    audio.samples[i] = smooth;
  }
  return audio;
}

async function run(colored) {
  const publicModel = await createVoiceLabModel({neuralTone:false});
  const reads = [], targets = [], stock = [];
  const fixtures = audio => colored ? applyKnownFilter(audio) : audio;
  try {
    for (const [promptId,text] of Object.entries(ENROLLMENT_PROMPTS)) {
      reads.push({promptId,...fixtures(await publicModel.renderPublicText(text,{mix}))});
    }
    for (const text of sentences) {
      targets.push(describe(resample(fixtures(await publicModel.renderPublicText(text,{mix})))));
      stock.push(describe(resample(await publicModel.renderPublicText(text,{mix:0}))));
    }
  } finally { await publicModel.close(); }

  const rows = sentences.map((sentence,i) => ({sentence,stock:distances(targets[i],stock[i])}));
  try {
    for (const referenceFilter of [false,true]) {
      // Separate sessions have identical states and take the same neural inference steps.
      const model = await createVoiceLabModel({neuralTone:false});
      try {
        const result = await model.fitReadings(reads,{analysis:false,synthesis:true});
        if (!result.profile) return {condition:colored?"colored":"original",accepted:false};
        for (const [i,text] of sentences.entries()) {
          const audio = await model.synthesizeText(result.profile,text,{referenceFilter});
          const error = distances(targets[i],describe(resample(audio)));
          rows[i][referenceFilter?"fittedWithFilter":"fitted"] = error;
          assert.ok(Object.values(error).every(Number.isFinite));
        }
        model.revoke(result.profile);
      } finally { await model.close(); }
    }
    return {condition:colored?"colored":"original",accepted:true,rows};
  } finally { for (const reading of reads) reading.samples.fill(0); }
}
console.log(JSON.stringify({mix,source:"KittenTTS Nano 0.8 INT8",conditions:[await run(false),await run(true)]},null,2));
