// Package the two fixed local adapter studies for blind listening.
import assert from "node:assert/strict";
import {createHash, randomUUID} from "node:crypto";
import {constants} from "node:fs";
import {open, rename, unlink} from "node:fs/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {checkedDir, readJson, root} from "./benchmark_voice_browser_fixtures.mjs";
import {encodeTrialWave, readWave, writeTrialFile} from "./render_voice_accent_transfer.mjs";
import {validateAdapterOutputs} from "./score_qwen_accent_adapter.mjs";

const speakers = ["kokoro", "kitten"];
const speakerNames = ["Kokoro", "Kitten"];
const armNames = ["reference", "base-two", "base-six", "adapt-two", "adapt-six"];
const sha = (bytes, encoding = "hex") => createHash("sha256").update(bytes).digest(encoding);

export async function verifyListeningTrial(dir, manifest, label, audio) {
  const clips = validateAdapterOutputs(manifest);
  const cases = [];
  for (const speaker of speakers) for (const index of [0, 1]) {
    const versions = clips.filter(clip => clip.speaker === speaker && clip.index === index);
    const sounds = {};
    for (const clip of versions) {
      const wave = await readWave(dir, clip, 15);
      try {
        const packed = encodeTrialWave(wave);
        try {
          assert.equal(sha(packed), clip.sha256, "The embedded WAV must match its sealed source");
          if (!audio.has(clip.sha256)) audio.set(clip.sha256, packed.toString("base64"));
        } finally { packed.fill(0); }
      } finally { wave.samples.fill(0); }
      sounds[clip.arm] = clip.sha256;
    }
    assert.ok(armNames.every(arm => Object.hasOwn(sounds, arm)));
    cases.push({speaker, index, text:versions[0].text, sounds});
  }
  return {label, cases};
}

function bindAdapterPlayer() {
  "use strict";
  const el = id => document.getElementById(id);
  const data = JSON.parse(el("study-data").textContent);
  const trial = el("trial");
  const speaker = el("speaker");
  const sentence = el("sentence");
  const comparison = el("comparison");
  const status = el("status");
  const mapping = el("mapping");
  const reveal = el("reveal");
  const player = el("player");
  const buttons = [el("play-reference"), el("play-a"), el("play-b")];
  const names = ["Reference", "A", "B"];
  const labels = {"base-two":"Base with two readings", "base-six":"Base with six readings",
    "adapt-two":"Fitted with two readings", "adapt-six":"Fitted with six readings"};
  const comparisons = [
    {text:"Base vs fitted with two readings", arms:["base-two", "adapt-two"]},
    {text:"Base vs fitted with six readings", arms:["base-six", "adapt-six"]},
    {text:"Base with two vs six readings", arms:["base-two", "base-six"]},
    {text:"Fitted with two vs six readings", arms:["adapt-two", "adapt-six"]},
  ];
  let current;
  let order;
  let active = null;
  let requestId = 0;

  function options(control, items) {
    items.forEach((text, i) => control.add(new Option(text, String(i))));
  }

  function reset() {
    requestId++;
    active = null;
    player.pause();
    player.removeAttribute("src");
    player.load();
    const source = data.speakers[Number(speaker.value)];
    const index = Number(sentence.value);
    current = data.trials[Number(trial.value)].cases.find(row => row.speaker === source && row.index === index);
    el("target-text").textContent = current.text;
    const pair = [...comparisons[Number(comparison.value)].arms];
    if ((crypto.getRandomValues(new Uint8Array(1))[0] & 1) === 1) pair.reverse();
    order = ["reference", ...pair];
    for (const button of buttons) button.setAttribute("aria-pressed", "false");
    mapping.hidden = true;
    mapping.textContent = "";
    reveal.disabled = false;
    status.textContent = "Choose a recording.";
  }

  async function play(index) {
    const attempt = ++requestId;
    const key = current.sounds[order[index]];
    const src = "data:audio/wav;base64," + data.audio[key];
    player.pause();
    if (player.getAttribute("src") !== src) player.src = src;
    player.currentTime = 0;
    active = names[index];
    for (const [i, button] of buttons.entries()) button.setAttribute("aria-pressed", String(i === index));
    status.textContent = "Loading " + active + ".";
    try {
      await player.play();
      if (requestId === attempt) status.textContent = "Playing " + active + ".";
    } catch {
      if (requestId === attempt) status.textContent = "Use the audio controls to play " + active + ".";
    }
  }

  options(trial, data.trials.map(item => item.label));
  options(speaker, data.speakerNames);
  options(sentence, data.trials[0].cases.filter(item => item.speaker === data.speakers[0]).map(item => item.text));
  options(comparison, comparisons.map(item => item.text));
  for (const control of [trial, speaker, sentence, comparison]) control.addEventListener("change", reset);
  for (const [i, button] of buttons.entries()) button.addEventListener("click", () => play(i));
  el("shuffle").addEventListener("click", reset);
  reveal.addEventListener("click", () => {
    mapping.textContent = "A plays " + labels[order[1]] + ". B plays " + labels[order[2]] + ".";
    mapping.hidden = false;
    reveal.disabled = true;
  });
  player.addEventListener("ended", () => { if (active) status.textContent = "Finished " + active + "."; });
  reset();
}

export function adapterListeningPage(trials, audio) {
  assert.ok([1, 2].includes(trials.length));
  const data = JSON.stringify({trials, audio:Object.fromEntries(audio), speakers, speakerNames}).replaceAll("<", "\\u003c");
  const script = "(" + bindAdapterPlayer.toString() + ")();";
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-${sha(script, "base64")}'; style-src 'unsafe-inline'; media-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'">
<title>Blind voice comparison | Care4</title>
<style>
:root{color-scheme:light;--ink:#1b2924;--sub:#526057;--line:#c6d1c8;--accent:#195542;--paper:#f7f9f5}
*{box-sizing:border-box}body{background:var(--paper);color:var(--ink);margin:0;font:1rem/1.5 system-ui,sans-serif}
main{max-width:54rem;margin:auto;padding:clamp(1rem,5vw,3rem)}
header{border-top:.25rem solid var(--accent);padding-top:1rem}
h1,h2{font-family:Georgia,serif;font-weight:500;line-height:1.15}
h1{font-size:clamp(2.1rem,6vw,3.7rem);margin:0}h2{font-size:clamp(1.35rem,4vw,2rem);margin:.3rem 0 1rem}
p{margin:.55rem 0;color:var(--sub)}.pickers{display:grid;grid-template-columns:1fr 1fr;gap:.9rem;margin:1.4rem 0}
label{display:grid;gap:.25rem;font-weight:650;min-width:0}select,button{font:inherit;color:var(--ink);background:#fff;border:1px solid var(--line);border-radius:.35rem}
select{min-height:2.7rem;width:100%;padding:.4rem .55rem}
section{background:#fff;border:1px solid var(--line);border-radius:.55rem;padding:clamp(.9rem,3vw,1.5rem)}
.buttons,.actions{display:flex;flex-wrap:wrap;gap:.55rem}button{min-height:2.65rem;padding:.45rem .8rem;cursor:pointer}
button:hover,button[aria-pressed=true]{background:#e5f2e9;border-color:var(--accent)}
button:disabled{cursor:default;opacity:.66}button:focus-visible,select:focus-visible,audio:focus-visible{outline:3px solid #1b638c;outline-offset:2px}
audio{display:block;width:min(100%,32rem);margin-top:1rem}.actions{margin-top:1rem}#status{min-height:1.5rem}
#mapping{color:var(--ink);font-weight:600;margin-top:1rem}
@media(max-width:34rem){.pickers{grid-template-columns:1fr;gap:.65rem}}
</style>
</head>
<body>
<main>
<header><h1>Blind voice comparison</h1>
<p>Compare Qwen recordings with two synthetic sources, Kokoro and Kitten. A and B get a fresh random order when you change a selection.</p></header>
<div class="pickers">
<label>Candidate<select id="trial"></select></label>
<label>Synthetic source<select id="speaker"></select></label>
<label>Test sentence<select id="sentence"></select></label>
<label>Comparison<select id="comparison"></select></label>
</div>
<section aria-labelledby="target-text">
<p>Target text</p><h2 id="target-text"></h2>
<div class="buttons" role="group" aria-label="Choose a recording">
<button id="play-reference" type="button" aria-pressed="false">Play reference</button>
<button id="play-a" type="button" aria-pressed="false">Play A</button>
<button id="play-b" type="button" aria-pressed="false">Play B</button>
</div>
<audio id="player" aria-label="Recording player" controls preload="none"></audio>
<p id="status" role="status"></p>
<div class="actions">
<button id="reveal" type="button" aria-controls="mapping">Reveal A and B</button>
<button id="shuffle" type="button">Shuffle A and B</button>
</div>
<p id="mapping" role="status" hidden></p>
</section>
<noscript>Enable JavaScript in this file to choose and play the recordings.</noscript>
</main>
<script type="application/json" id="study-data">${data}</script>
<script id="controls">${script}</script>
</body>
</html>
`;
}

export async function publishListeningPage(dir, page, previous = page) {
  const final = path.join(dir, "listen.html");
  let handle;
  try { handle = await open(final, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK); }
  catch (error) {
    if (error.code === "ENOENT") return writeTrialFile(dir, "listen.html", page);
    throw error;
  }
  try {
    const stat = await handle.stat();
    assert.ok(stat.isFile() && [page.length, previous.length].includes(stat.size), "The listening page has local changes");
    const existing = await handle.readFile();
    if (existing.equals(page)) return;
    assert.ok(existing.equals(previous), "The listening page has local changes");
  } finally { await handle.close(); }
  const draft = randomUUID() + ".html";
  await writeTrialFile(dir, draft, page);
  try { await rename(path.join(dir, draft), final); }
  finally { await unlink(path.join(dir, draft)).catch(error => { if (error.code !== "ENOENT") throw error; }); }
}

async function main() {
  assert.equal(process.argv.length, 2, "Expected the fixed synthetic adapter comparison");
  const studyDir = path.join(root, ".care4/voice-evaluation");
  const primaryDir = await checkedDir(path.join(studyDir, "weight-adapter-v1"));
  const audio = new Map();
  const primary = await verifyListeningTrial(primaryDir, await readJson(primaryDir, "outputs.json"), "Token weights", audio);
  const previous = Buffer.from(adapterListeningPage([primary], audio));
  let decoder, decoderDir, decoderManifest;
  try {
    decoderDir = await checkedDir(path.join(studyDir, "decoder-adapter-v1"));
    decoderManifest = await readJson(decoderDir, "outputs.json");
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  if (decoderManifest !== undefined) decoder = await verifyListeningTrial(decoderDir, decoderManifest, "Decoder weights", audio);
  const trials = decoder ? [primary, decoder] : [primary];
  const page = decoder ? Buffer.from(adapterListeningPage(trials, audio)) : previous;
  await publishListeningPage(primaryDir, page, previous);
  process.stdout.write(JSON.stringify({path:path.join(primaryDir, "listen.html"), trials:trials.map(t => t.label),
    uniqueAudio:audio.size}) + "\n");
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  main().catch(error => { process.stderr.write(error.message + "\n"); process.exitCode = 1; });
}
