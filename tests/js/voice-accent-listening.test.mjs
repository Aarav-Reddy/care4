import assert from "node:assert/strict";
import {mkdir, mkdtemp, readFile, realpath, rm, symlink, unlink, writeFile} from "node:fs/promises";
import path from "node:path";
import test from "node:test";
import {fileURLToPath} from "node:url";
import {listeningPage, saveListeningPage} from "../../scripts/present_voice_accent_transfer.mjs";

test("the player exposes only real waveforms and labels unavailable arms", () => {
  const row = {id:"indian", label:"Indian English probe", index:0, clips:{reference:{file:"indian-reference-0.wav"}}};
  const page = listeningPage([row], ["First <sentence>.", "Second sentence."]);
  assert.match(page, /First &lt;sentence&gt;/u);
  assert.match(page, /aria-label="Edited stops and vowel in “open”, Source"/u);
  assert.match(page, /failed a listening check/u);
  assert.doesNotMatch(page, /Indian English probe/u);
  assert.equal([...page.matchAll(/data-file="indian-reference-0.wav"/gu)].length, 1);
  assert.equal([...page.matchAll(/No generated recording/gu)].length, 4);
  assert.throws(() => listeningPage([{...row, clips:{reference:{file:"../private.wav"}}}], ["One.", "Two."]));
});

test("regeneration preserves local page edits and rejects links", async () => {
  const scratch = fileURLToPath(new URL("../../.care4", import.meta.url));
  await mkdir(scratch, {recursive:true, mode:0o700});
  assert.equal(await realpath(scratch), scratch);
  const dir = await mkdtemp(path.join(scratch, "listening-test-"));
  const dest = path.join(dir, "listen.html");
  try {
    const page = Buffer.from(listeningPage([], ["One.", "Two."]));
    await saveListeningPage(dir, page);
    await saveListeningPage(dir, page);
    assert.deepEqual(await readFile(dest), page);
    await writeFile(dest, "user edits");
    await assert.rejects(saveListeningPage(dir, page), /local changes/u);
    assert.equal(await readFile(dest, "utf8"), "user edits");
    await unlink(dest);
    await writeFile(path.join(dir, "target"), "local content");
    await symlink("target", dest);
    await assert.rejects(saveListeningPage(dir, page), {code:"ELOOP"});
    assert.equal(await readFile(path.join(dir, "target"), "utf8"), "local content");
  } finally { await rm(dir, {recursive:true, force:true}); }
});
