// Exercise the real worker message handler and WASM inference without a server.
// Only the worker host and HTTP asset transport are replaced. PCM stays in memory.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const {createHash} = require("node:crypto");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const root = path.resolve(__dirname, "..");
const assets = path.join(root, ".care4", "voice-models");
const runtime = path.join(assets, "onnxruntime-web");

async function withWorker(file, weights, exercise) {
  assert.equal(await fs.realpath(assets), assets);
  assert.equal(await fs.realpath(runtime), runtime);
  weights = new Map(weights);
  weights.set("ort-wasm-simd-threaded.wasm", path.join(runtime, "ort-wasm-simd-threaded.wasm"));
  const directory = await fs.mkdtemp(path.join(assets, "smoke-"));
  const copied = [
    [path.join(root, "static/js", file), "worker.mjs", null],
    [path.join(runtime, "ort.wasm.min.mjs"), "ort.wasm.min.mjs",
      "d5a6d7bc8ee587648fb3742dde8c0094d17cbd3822a68bbec8ddfcd4f2adb88e"],
    [path.join(runtime, "ort-wasm-simd-threaded.mjs"), "ort-wasm-simd-threaded.mjs",
      "5687566b1bc1c8cf628d76c2ddb16b2a3b81a7997273d4666564880495088e57"],
  ];
  try {
    for (const [source, target, digest] of copied) {
      assert.equal(await fs.realpath(source), source);
      const script = await fs.readFile(source);
      if (digest) assert.equal(createHash("sha256").update(script).digest("hex"), digest);
      await fs.writeFile(path.join(directory, target), script, {flag: "wx", mode: 0o600});
    }
    const worker = pathToFileURL(path.join(directory, "worker.mjs"));
    const assetsRead = [];
    globalThis.fetch = async (url, options) => {
      const name = path.basename(url.pathname);
      assert.equal(url.href, new URL(name, worker).href);
      assert.equal(options.mode, "same-origin");
      assert.equal(options.redirect, "error");
      assert.ok(weights.has(name));
      const source = weights.get(name);
      assert.equal(await fs.realpath(source), source);
      const data = await fs.readFile(source);
      assetsRead.push(name);
      const response = new Response(data, { headers: { "Content-Length": String(data.length) } });
      Object.defineProperty(response, "url", {value: url.href});
      return response;
    };
    globalThis.WorkerGlobalScope = class {};
    globalThis.self = new WorkerGlobalScope();
    self.location = worker;
    await import(worker.href);
    let output;
    self.postMessage = (reply, transfer) => {
      output = structuredClone(reply, {transfer: transfer || []});
    };
    const send = async (data) => {
      output = null;
      await self.onmessage({data});
      return output;
    };
    const result = await exercise(send, assetsRead);
    assert.deepEqual(assetsRead.sort(), Array.from(weights.keys()).sort());
    return result;
  } finally {
    for (const [, name] of copied) await fs.rm(path.join(directory, name), {force: true});
    await fs.rmdir(directory);
  }
}

const tts = path.join(assets, "kitten-nano-0.8-int8");
const speechFiles = [
  ["model.onnx", path.join(tts, "kitten_tts_nano_v0_8.onnx")],
  ["preset.f32", path.join(tts, "preset.f32")],
];

module.exports = {withWorker, assets, speechFiles};
