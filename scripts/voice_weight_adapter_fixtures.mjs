// Prepare two fixed synthetic speakers. The Qwen training process reads enrollment files only.
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {lstat, mkdir} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, enrollment, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {createHeldOutKittenFixture} from "./benchmark_voice_accent.mjs";
import {enrollmentPhones} from "./benchmark_voice_enrollment.mjs";
import {createKokoroFixture} from "./benchmark_voice_transfer.mjs";
import {basePracticePhones} from "./voice_lab_text.mjs";
import {comparisonWave} from "./voice_listening_comparison.mjs";
import {encodeTrialWave, readWave, writeTrialFile} from "./render_voice_accent_transfer.mjs";

const parent = path.join(root, ".care4/voice-evaluation");
const dir = path.join(parent, "weight-adapter-v1");
const study = await readJson(await checkedDir(path.join(root, "docs/research")), "voice-weight-adapter-protocol.json");
const checksum = bytes => createHash("sha256").update(bytes).digest("hex");
const serialize = data => Buffer.from(JSON.stringify(data, null, 2) + "\n");

async function prepare() {
  await checkedDir(parent);
  await mkdir(dir, {recursive:true, mode:0o700});
  await checkedDir(dir);
  // Keep the captured Kokoro noise realization for exact replay.
  const sealed = await lstat(path.join(dir, "training.json")).catch(error => {
    if (error.code === "ENOENT") return undefined;
    throw error;
  });
  if (sealed) {
    const captures = [
      ["training.json", "5d8994b7bdef4dfe2c8fc04957a867c25f979473a3fdac4ee3c459268e3911f8"],
      ["references.json", "473a48ae8c89124f4e09029d2a1b528c4113c62a8a580792539a248a07a14bf0"],
    ];
    for (const [file, hash] of captures) {
      const {clips} = await readJson(dir, file, hash);
      for (const clip of clips) (await readWave(dir, clip, 8)).samples.fill(0);
    }
    console.log("Verified all 16 frozen synthetic recordings.");
    return;
  }
  const training = [], references = [];
  const prompts = Object.entries(enrollment).map(([id,text]) => ({text, phones:enrollmentPhones[id]}));
  const targets = study.sentences.map(row => ({text:row.text, phones:row.kokoroPhones}));
  assert.equal(new Set([...prompts, ...targets].map(r => r.text)).size, 8);
  for (const speaker of study.speakers) {
    assert.ok(["kokoro", "kitten"].includes(speaker));
    const source = speaker === "kokoro" ? await createKokoroFixture() : await createHeldOutKittenFixture(study.sourcePresets.kitten);
    try {
      for (const [slot, {text,phones}] of [...prompts, ...targets].entries()) {
        const train = slot < prompts.length;
        const index = train ? slot : slot - prompts.length;
        const arm = train ? "enroll" : "reference";
        const file = speaker + "-" + arm + "-" + index + ".wav";
        const audio = speaker === "kokoro" ? await source.render(phones) : await source(text, "PLAIN.STANDARD.CLEAR", null, 0.8, basePracticePhones);
        try {
          const bytes = encodeTrialWave(audio);
          await writeTrialFile(dir, file, bytes);
          (train ? training : references).push({speaker, arm, index, text, file, sha256:checksum(bytes)});
        } finally { audio.samples.fill(0); }
      }
    } finally { await source.close(); }
  }
  const inputs = serialize({version:1, syntheticOnly:true, clips:training});
  await writeTrialFile(dir, "references.json", serialize({version:1, syntheticOnly:true, clips:references}));
  await writeTrialFile(dir, "training.json", inputs);
  console.log("Prepared 12 enrollment and four test recordings. Enrollment manifest SHA-256 " + checksum(inputs));
}

async function present() {
  await checkedDir(dir);
  const {clips} = await readJson(dir, "outputs.json");
  assert.equal(clips.length, 20);
  for (const speaker of study.speakers) {
    for (const [index,{text}] of study.sentences.entries()) {
      const sounds = [];
      try {
        for (const arm of ["reference", "base-two", "adapt-two", "base-six", "adapt-six"]) {
          const rows = clips.filter(r => r.speaker === speaker && r.arm === arm && r.index === index);
          assert.equal(rows.length, 1);
          assert.equal(rows[0].text, text);
          assert.equal(rows[0].file, speaker + "-" + arm + "-" + index + ".wav");
          sounds.push(await readWave(dir, rows[0], 12));
        }
        const name = speaker + "-comparison-" + index;
        await writeTrialFile(dir, name + ".wav", comparisonWave(sounds).wav);
        await writeTrialFile(dir, name + "-six.wav", comparisonWave([sounds[0],sounds[3],sounds[4]]).wav);
        await writeTrialFile(dir, name + "-two-six.wav", comparisonWave([sounds[0],sounds[1],sounds[4]]).wav);
      } finally { for (const sound of sounds) sound.samples.fill(0); }
    }
  }
  console.log("Verified 20 WAVs. Prepared twelve level-matched comparisons.");
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  assert.ok(process.argv.length === 3 && ["prepare","present"].includes(process.argv[2]));
  await (process.argv[2] === "prepare" ? prepare() : present());
}
