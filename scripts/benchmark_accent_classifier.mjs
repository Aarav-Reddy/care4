// All inputs are newly generated public synthetic speech. The worker stores no clip or embedding.
import {pathToFileURL} from "node:url";
import {resolve} from "node:path";
import {classifyAccentReferences} from "./voice_accent_classifier.mjs";
import {createVoiceLabModel, ENROLLMENT_PROMPTS} from "./voice_lab_model.mjs";
import {createKokoroFixture} from "./benchmark_voice_transfer.mjs";

export async function compareSyntheticReferenceGroups() {
  const lab = await createVoiceLabModel({neuralTone:false, referenceClassifier:false});
  const clips = [];
  let kokoro;
  try {
    kokoro = await createKokoroFixture();
    for (const settings of [{mix:0}, {mix:0.5, accent:{rhoticity:"r_absent", bath:"broad_a"}}]) {
      for (const text of Object.values(ENROLLMENT_PROMPTS)) clips.push(await lab.renderPublicText(text,settings));
    }
    for (const phones of ["ðə lˈɑːst tˈɑːsk nˈidz mˈɔː kˈɛə.", "plˈiz ˈɑːsk fɔː mˈɔː tˈIm ˈɑːftə klˈɑːs."]) {
      clips.push(await kokoro.render(phones));
    }
    clips.push({samples:new Float32Array(16000), sampleRate:16000});
    const cases = {
      kittenStock: [0,1], kittenChangedVowelsAndR: [2,3], kokoroIsabella: [4,5],
      kokoroThenKitten: [4,1], kittenThenKokoro: [0,5], silenceThenKitten: [6,1],
    };
    const results = {};
    for (const [name, positions] of Object.entries(cases)) {
      results[name] = await classifyAccentReferences(positions.map(i => clips[i]));
    }
    return {model:"Jzuluaga/accent-id-commonaccent_ecapa", revision:"14bebf44b7e7a34204d0acc2c897935945fb5c51",
      comparedReadings:Object.values(ENROLLMENT_PROMPTS), syntheticOnly:true, humanSpeakers:0,
      thresholds:{minimumTopCosine:0.15, minimumCosineMargin:0.035, matchingReadingsRequired:2},
      interpretation:"Reference-group agreement on synthetic audio. No human accent labels or population accuracy.", results};
  } finally {
    clips.forEach(r => r.samples.fill(0));
    await lab.close();
    await kokoro?.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  compareSyntheticReferenceGroups().then(results => console.log(JSON.stringify(results,null,2)))
    .catch(() => { console.error("Synthetic reference-group benchmark failed."); process.exitCode = 1; });
}
