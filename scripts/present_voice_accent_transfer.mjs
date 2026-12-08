import assert from "node:assert/strict";
import {createHash, randomUUID} from "node:crypto";
import {constants} from "node:fs";
import {open, rename, unlink} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {comparisonWave} from "./voice_listening_comparison.mjs";
import {readWave, selectSyntheticSource, writeTrialFile} from "./render_voice_accent_transfer.mjs";

const probeIds = ["indian", "nigerian", "hong-kong"];
const profiles = ["control", ...probeIds];
const settings = new Map([
  ["indian", "Edited stops and vowel in “open”"],
  ["nigerian", "Edited vowels and r after a vowel"],
  ["hong-kong", "Edited th, word endings, and r after a vowel"],
  ["control", "Original stock voice"],
]);
const versions = ["reference", "openvoice-two", "openvoice-six", "qwen-two", "qwen-six"];
const headings = ["Source", "OpenVoice · 2", "OpenVoice · 6", "Qwen · 2", "Qwen · 6"];
const escape = value => value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");

export function listeningPage(rows, sentences) {
  assert.equal(sentences.length, 2);
  const blocks = sentences.map((sentence, index) => {
    const table = rows.filter(r => r.index === index).map(r => {
      const setting = settings.get(r.id);
      assert.ok(setting, "Unknown pronunciation setting");
      const buttons = versions.map((arm, i) => {
        const clip = r.clips[arm];
        if (!clip) return '<td><span aria-label="No generated recording">Unavailable</span></td>';
        assert.equal(clip.file, r.id + "-" + arm + "-" + index + ".wav");
        const label = setting + ", " + headings[i];
        return '<td><button type="button" data-file="' + clip.file + '" aria-label="' + escape(label) + '">' + headings[i] + '</button></td>';
      });
      return '<tr><th scope="row">' + escape(setting) + '</th>' + buttons.join("") + '</tr>';
    });
    return '<section><h2>' + escape(sentence) + '</h2><div class="scroll"><table><thead><tr><th>Pronunciation setting</th>' +
      headings.map(h => "<th>" + h + "</th>").join("") + '</tr></thead><tbody>' + table.join("") + '</tbody></table></div></section>';
  });
  const script = `const audio=document.querySelector("audio"),status=document.querySelector("#status");
document.addEventListener("click",async e=>{
 const b=e.target.closest("button[data-file]"); if(!b)return;
 audio.pause(); audio.src=b.dataset.file; status.textContent=b.getAttribute("aria-label")+" — "+b.closest("section").querySelector("h2").textContent;
 try{await audio.play()}catch(error){if(error.name!=="AbortError")status.textContent="Use the audio controls to play this recording."}
});`;
  const sha = createHash("sha256").update(script).digest("base64");
  return `<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-${sha}'; media-src 'self' file:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>Pronunciation experiment · Care4</title>
<style>*{box-sizing:border-box}body{margin:0;background:#f7f8f4;color:#173b37;font:1rem/1.5 Inter,system-ui,sans-serif}main{max-width:65rem;margin:auto;padding:clamp(1rem,4vw,3rem)}h1,h2{font-family:Georgia,serif;font-weight:500;line-height:1.2}h1{font-size:clamp(2rem,5vw,3.6rem);margin:0}h2{margin:1.8rem 0 .7rem}.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;background:white}th,td{text-align:left;padding:.45rem;border-bottom:1px solid #c9d4cd}thead th{font-size:.85rem}button{font:inherit;color:#154e45;border:1px solid #94aaa2;border-radius:.3rem;background:white;padding:.5rem;white-space:nowrap;cursor:pointer}button:hover,button:focus-visible{background:#e1efe7}button:focus-visible{outline:3px solid #245b87}p{max-width:70ch}audio{width:min(28rem,100%)}#status{min-height:1.5em}</style><main><h1>Pronunciation experiment</h1><p>All source clips use one synthetic voice. The edits failed a listening check for the requested regional accents.</p><p>Play the original stock voice first. Compare it with each edited source, then its imitations. The numbers show how many readings each model received.</p><audio controls preload="none" aria-label="Selected recording"></audio><p id="status" role="status" aria-live="polite">Choose a recording below.</p>${blocks.join("")}</main><script>${script}</script></html>`;
}

async function writeGroupComparison(dir, records, name) {
  const clips = [];
  try {
    for (const record of records) clips.push(await readWave(dir, record, 15));
    const mixed = comparisonWave(clips);
    await writeTrialFile(dir, name, mixed.wav);
    return mixed.seconds;
  } finally { for (const s of clips) s.samples.fill(0); }
}

// Earlier player links stay valid. Only replace the exact superseded, generated HTML.
const legacyPageSha256 = "2b6dd04ca4a5cfac18c39549ac0f62217abb09ddc20b834808c26501926ace97";
export async function saveListeningPage(dir, bytes) {
  const destination = path.join(dir, "listen.html");
  let handle;
  try {
    handle = await open(destination, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  } catch (error) {
    if (error.code === "ENOENT") return writeTrialFile(dir, "listen.html", bytes);
    throw error;
  }
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && stat.size <= 65536, "Unexpected listening page");
    const existing = await handle.readFile();
    if (existing.equals(bytes)) return;
    assert.equal(createHash("sha256").update(existing).digest("hex"), legacyPageSha256,
      "The listening page has local changes");
  } finally { await handle.close(); }
  const draft = randomUUID() + ".html";
  await writeTrialFile(dir, draft, bytes);
  try { await rename(path.join(dir, draft), destination); }
  finally { await unlink(path.join(dir, draft)).catch(error => { if (error.code !== "ENOENT") throw error; }); }
}

async function main() {
  const args = process.argv.slice(2);
  assert.ok(args.length === 0 || (args.length === 1 && args[0] === "--sources"));
  const dir = await checkedDir(path.join(root, ".care4/voice-evaluation/accent-transfer"));
  const manifest = await readJson(dir, "source-manifest.json");
  const firstReferences = probeIds.map(id => selectSyntheticSource(manifest, id).reference[0]);
  const sourceComparison = {sourceComparisonOrder:probeIds,
    sourceComparisonSeconds:await writeGroupComparison(dir, firstReferences, "source-comparison.wav")};
  if (args.length) {
    console.log(JSON.stringify(sourceComparison));
    return;
  }
  const rows = [];
  for (const id of profiles) {
    const source = selectSyntheticSource(manifest, id);
    const batches = new Map();
    for (const arm of versions.slice(1)) {
      const batch = await readJson(dir, id + "-" + arm + ".json");
      assert.equal(batch.source, id); assert.equal(batch.arm, arm);
      batches.set(arm, batch);
    }
    for (const [index, reference] of source.reference.entries()) {
      const clips = {}, sounds = [];
      try {
        for (const arm of versions) {
          const record = arm === "reference" ? reference : batches.get(arm).clips.find(r => r.index === index);
          if (!record) continue;
          assert.equal(record.file, id + "-" + arm + "-" + index + ".wav");
          assert.equal(record.text, reference.text);
          const sound = await readWave(dir, record, 15);
          clips[arm] = {file:record.file, sha256:record.sha256};
          sounds.push(sound);
        }
        if (sounds.length >= 3 && sounds.length % 2 === 1) {
          const mixed = comparisonWave(sounds);
          await writeTrialFile(dir, id + "-comparison-" + index + ".wav", mixed.wav);
        }
        rows.push({id, index, clips});
      } finally {
        for (const s of sounds) s.samples.fill(0);
      }
    }
  }
  const qwenSecond = rows.filter(row => row.id !== "control" && row.index === 1).map(row => row.clips["qwen-six"]);
  if (qwenSecond.length === probeIds.length && qwenSecond.every(Boolean)) {
    await writeGroupComparison(dir, qwenSecond, "qwen-six-comparison.wav");
  }
  await saveListeningPage(dir, Buffer.from(listeningPage(rows, manifest.sources[0].reference.map(r => r.text))));
  console.log(JSON.stringify({cases:rows.length, choices:rows.reduce((n,r) => n + Object.keys(r.clips).length, 0), ...sourceComparison}));
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => { console.error(error.message); process.exitCode = 1; });
}
