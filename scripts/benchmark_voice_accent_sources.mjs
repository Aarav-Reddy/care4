// Offline source speech for a matched, synthetic pronunciation comparison.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { constants } from "node:fs";
import { link, mkdir, mkdtemp, open, realpath, rename, rmdir, unlink, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import kitten from "../static/js/kitten-worker.js";
import { createHeldOutKittenFixture } from "./benchmark_voice_accent.mjs";
import { ACCENT_PROMPTS } from "./voice_lab_accent.mjs";
import { EXTRA_ENROLLMENT_PROMPTS } from "./voice_enrollment.mjs";
import { basePracticePhones } from "./voice_lab_text.mjs";

const root = fileURLToPath(new URL("../", import.meta.url));
const outputParent = path.join(root, ".care4/voice-evaluation");
const output = path.join(outputParent, "accent-transfer");
const protocolFile = path.join(root, "docs/research/voice-accent-profile-protocol.json");
const manifestName = "source-manifest.json";
const caseIds = ["control", "indian", "nigerian", "hong-kong"];
const preset = "expr-voice-4-f";
const style = "PLAIN.STANDARD.CLEAR";
const source = Object.freeze({
  model: "KittenML/kitten-tts-nano-0.8-int8",
  modelSha256: "f7b0afcbee92870b32b8e0276d855b954dc25470c9f051b376ac7eee537c76fc",
  preset,
  presetArchiveSha256: "8aa7cee235abb0739cb51e6559685f65a4dacd95568833d05699b1633f519b3f",
  seedRole: "challenge",
  speed: 0.8,
  peak: 0.9,
  sampleRate: 24000,
  format: "WAV PCM16 mono",
});
const enrollment = Object.entries({ ...ACCENT_PROMPTS, ...EXTRA_ENROLLMENT_PROMPTS });
const referenceTexts = ["Do not open that blue door.", "Please bring the warm water."];
const rows = [
  ...enrollment.map(([promptId, text], number) => ({ group: "enrollment", promptId, text, number })),
  ...referenceTexts.map((text, number) => ({ group: "reference", text, number })),
];
const studyWords = new Set(rows.flatMap(({ text }) => text.toLowerCase().match(/[a-z]+/gu)));

function hash(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}

function resolver(words) {
  return word => Object.hasOwn(words, word) ? words[word] : basePracticePhones(word);
}

export function validateSourceProtocol(protocol) {
  assert.equal(protocol?.version, 1, "Unsupported source protocol");
  assert.equal(protocol.sourcePreset, "Kitten " + preset);
  assert.equal(protocol.sourceSeedRole, source.seedRole);
  assert.equal(protocol.sourceSpeed, source.speed);
  assert.deepEqual(protocol.referenceTexts, referenceTexts);
  assert.ok(Array.isArray(protocol.profiles) && protocol.profiles.length > 0 &&
    protocol.profiles.length <= caseIds.length && protocol.profiles[0]?.id === "control");
  let previousIndex = -1;
  for (const profile of protocol.profiles) {
    const index = caseIds.indexOf(profile?.id);
    assert.ok(index > previousIndex, "Unknown, duplicated or out-of-order source profile");
    previousIndex = index;
    assert.ok(typeof profile.label === "string" && /^[A-Za-z0-9 ()\-.,]{1,120}$/u.test(profile.label));
    assert.ok(typeof profile.description === "string" && profile.description.length > 0 && profile.description.length <= 2000);
    assert.ok(profile.words && Object.getPrototypeOf(profile.words) === Object.prototype);
    assert.equal(Object.keys(profile.words).length === 0, index === 0, "Only the control uses stock words alone");
    for (const [word, phones] of Object.entries(profile.words)) {
      assert.ok(studyWords.has(word), "Pronunciation word is outside the fixed study texts");
      assert.ok(typeof phones === "string" && phones.length <= 48 && /^[\p{L}\p{M}ˈˌː]+$/u.test(phones),
        "Invalid pronunciation symbols");
      assert.notEqual(phones, basePracticePhones(word), "Replacement must change the stock pronunciation");
    }
    for (const { text } of rows) kitten.prepareText(text, style, resolver(profile.words));
  }
  return protocol.profiles;
}

export function sourceWave({ samples, sampleRate }) {
  const rate = source.sampleRate;
  assert.equal(sampleRate, rate);
  assert.ok(samples instanceof Float32Array && samples.length >= rate / 2 && samples.length <= rate * 6,
    "Source duration is outside 0.5 to 6 seconds");
  assert.ok(samples.every(Number.isFinite), "Invalid source samples");
  const peak = samples.reduce((highest, sample) => Math.max(highest, Math.abs(sample)), 0);
  assert.ok(peak >= 0.012, "Source has no audible speech");
  const wav = Buffer.alloc(44 + 2 * samples.length);
  wav.write("RIFF", 0);
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(rate, 24);
  wav.writeUInt32LE(rate * 2, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(samples.length * 2, 40);
  const gain = 32767 * source.peak / peak;
  for (const [i, sample] of samples.entries()) wav.writeInt16LE(Math.round(sample * gain), 44 + 2 * i);
  return wav;
}

async function readBounded(file, maxBytes) {
  const handle = await open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size <= maxBytes, "Invalid source study file");
    const bytes = Buffer.alloc(stat.size);
    for (let offset = 0; offset < bytes.length;) {
      const { bytesRead } = await handle.read(bytes, offset, bytes.length - offset, offset);
      assert.ok(bytesRead > 0, "Incomplete source study file");
      offset += bytesRead;
    }
    return bytes;
  } finally {
    await handle.close();
  }
}

function sourceEntry(profile) {
  const identity = {
    id: profile.id,
    label: profile.label,
    description: profile.description,
    words: Object.fromEntries(Object.keys(profile.words).sort().map(word => [word, profile.words[word]])),
  };
  return { ...identity, profileSha256: hash(JSON.stringify(identity)), enrollment: [], reference: [] };
}

function clipEntry(profile, { group, number, promptId, text }) {
  const ids = kitten.prepareText(text, style, resolver(profile.words));
  return {
    text,
    file: `${profile.id}-${group === "enrollment" ? "enroll" : group}-${number}.wav`,
    ...(promptId && { promptId }),
    phonesSha256: hash(ids.join(",")),
  };
}

async function existingSources(profiles) {
  let bytes;
  try { bytes = await readBounded(path.join(output, manifestName), 64_000); }
  catch (error) {
    if (error.code === "ENOENT") return [];
    throw error;
  }
  const manifest = JSON.parse(bytes);
  assert.equal(manifest.version, 1);
  assert.equal(manifest.syntheticOnly, true);
  assert.deepEqual(manifest.source, source, "Source conditioning changed");
  assert.ok(Array.isArray(manifest.sources) && manifest.sources.length <= profiles.length);
  for (const [i, recorded] of manifest.sources.entries()) {
    const profile = profiles[i];
    const expected = sourceEntry(profile);
    for (const clip of rows) {
      const next = clipEntry(profile, clip);
      const wav = await readBounded(path.join(output, next.file), 44 + source.sampleRate * 12);
      expected[clip.group].push({ ...next, samples: (wav.length - 44) / 2, sha256: hash(wav) });
    }
    assert.deepEqual(recorded, expected, "Existing source differs from the registered profile or WAV hashes");
  }
  return manifest.sources;
}

async function renderProfile(profile, staging) {
  const render = await createHeldOutKittenFixture(preset);
  const entry = sourceEntry(profile);
  const staged = [];
  try {
    for (const clip of rows) {
      const audio = await render(clip.text, style, null, source.speed, resolver(profile.words));
      try {
        const record = clipEntry(profile, clip);
        assert.ok(audio.samples.length <= 6 * source.sampleRate,
          `${profile.id} ${record.file} is ${(audio.samples.length / source.sampleRate).toFixed(3)} seconds`);
        const wav = sourceWave(audio);
        const next = { ...record, samples: audio.samples.length, sha256: hash(wav) };
        const file = path.join(staging, record.file);
        staged.push(file);
        await writeFile(file, wav, { flag: "wx", mode: 0o600 });
        entry[clip.group].push(next);
      } finally { audio.samples.fill(0); }
    }
    for (const clip of [...entry.enrollment, ...entry.reference]) {
      const destination = path.join(output, clip.file);
      try { await link(path.join(staging, clip.file), destination); }
      catch (error) {
        if (error.code !== "EEXIST") throw error;
        const wav = await readBounded(destination, 44 + source.sampleRate * 12);
        assert.equal(hash(wav), clip.sha256, "Existing source WAV differs from the repeat render");
      }
    }
    return entry;
  } finally {
    await render.close();
    for (const file of staged) {
      try { await unlink(file); }
      catch (error) { if (error.code !== "ENOENT") throw error; }
    }
  }
}

async function main() {
  const mode = process.argv[2];
  assert.ok(process.argv.length === 2 || (process.argv.length === 3 && mode === "--control"),
    "Usage: node scripts/benchmark_voice_accent_sources.mjs [--control]");
  assert.equal(await realpath(protocolFile), protocolFile);
  const protocol = JSON.parse(await readBounded(protocolFile, 64_000));
  const profiles = validateSourceProtocol(protocol);
  assert.equal(await realpath(outputParent), outputParent);
  try { await mkdir(output, { mode: 0o700 }); }
  catch (error) { if (error.code !== "EEXIST") throw error; }
  assert.equal(await realpath(output), output);
  const lockPath = path.join(output, "source-manifest.lock");
  const lock = await open(lockPath, "wx", 0o600);
  try {
    const sources = await existingSources(profiles);
    const pending = profiles.slice(sources.length, mode === "--control" ? 1 : undefined);
    if (!pending.length) {
      console.log(`Verified ${sources.length} existing synthetic source profiles and clip hashes.`);
      return;
    }
    const staging = await mkdtemp(path.join(output, ".source-"));
    const draft = path.join(staging, manifestName);
    try {
      for (const profile of pending) {
        sources.push(await renderProfile(profile, staging));
        const manifest = { version: 1, syntheticOnly: true, source, sources };
        await writeFile(draft, JSON.stringify(manifest, null, 2) + "\n", { flag: "wx", mode: 0o600 });
        await rename(draft, path.join(output, manifestName));
        console.log(`Prepared ${profile.id} with six enrollment and two reference WAV files.`);
      }
    } finally {
      try { await unlink(draft); }
      catch (error) { if (error.code !== "ENOENT") throw error; }
      await rmdir(staging);
    }
  } finally {
    await lock.close();
    await unlink(lockPath);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => { console.error("Synthetic accent source generation failed. " + error.message); process.exitCode = 1; });
}
