// Fixed-source test of one part of enrollment. All inputs come from public synthetic speech.
import {createVoiceLabModel, ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {EXTRA_ENROLLMENT_PROMPTS} from "./voice_enrollment.mjs";
import {measureResponse, fitResponse, applyResponse, clearResponse} from "./voice_lab_response.mjs";
import {describe, distances, resample} from "./benchmark_voice_lab.mjs";

const heldOut = ["The red light is on.", "Where should I put the clean towel?", "Please have a seat."];
const conditions = ["clean", "consistent low-pass", "first reading differs"];
const copy = audio => ({samples:audio.samples.slice(), sampleRate:audio.sampleRate});

function color(audio, filtered) {
  const out = copy(audio);
  if (filtered) {
    let previous = 0;
    for (let i = 0; i < out.samples.length; i++) {
      previous += 0.16 * (out.samples[i] - previous);
      out.samples[i] = previous;
    }
  }
  return out;
}

function compare(readings, tests, condition) {
  const pairs = readings.map((source, i) => {
    const observed = color(source, condition !== "clean" && (condition !== "first reading differs" || i !== 0));
    try { return [measureResponse(observed), measureResponse(source)]; }
    finally { observed.samples.fill(0); }
  });
  const short = fitResponse(pairs.slice(0,2));
  const extended = fitResponse(pairs);
  try {
    return tests.map((audio, i) => {
      const goal = describe(resample(color(audio, condition !== "clean")));
      function error(candidate) {
        return distances(goal, describe(resample(candidate))).envelopeDb;
      }
      return {text:heldOut[i], stockDb:error(copy(audio)), twoDb:error(applyResponse(copy(audio), short)),
        sixDb:error(applyResponse(copy(audio), extended))};
    });
  } finally {
    clearResponse(short);
    clearResponse(extended);
    for (const pair of pairs) for (const observation of pair) clearResponse(observation);
  }
}

const model = await createVoiceLabModel({neuralTone:false, referenceClassifier:false});
const readings = [], tests = [];
try {
  for (const prompt of Object.values({...ENROLLMENT_PROMPTS,...EXTRA_ENROLLMENT_PROMPTS})) {
    readings.push(await model.renderPublicText(prompt, {mix:0.78}));
  }
  for (const text of heldOut) tests.push(await model.renderPublicText(text, {mix:0.78}));
  const results = Object.fromEntries(conditions.map(condition => [condition, compare(readings, tests, condition)]));
  console.log(JSON.stringify({source:"One synthetic Kitten voice; fixed waveform across conditions",
    units:"dB spectral-envelope error", results}, null, 2));
} finally {
  for (const audio of [...readings,...tests]) audio.samples.fill(0);
  await model.close();
}
