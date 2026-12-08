// The local worker owns one speaker. No arguments or environment values contain voice data.
import {spawn} from "node:child_process";
import {fileURLToPath} from "node:url";

const runtime = fileURLToPath(new URL("../.care4/voice-models/reference-runtime/bin/python", import.meta.url));
const worker = fileURLToPath(new URL("./voice_openvoice.py", import.meta.url));
const maxResult = 31 * 24000 * 4;

export async function createToneConverter(recordings, pooling = "consensus", matched = null, comparison = false) {
  if (!Array.isArray(recordings) || recordings.length < 2 || recordings.length > 6 ||
      typeof comparison !== "boolean" || (comparison && recordings.length < 3) ||
      !["consensus","mean"].includes(pooling) || (matched !== null && (!Array.isArray(matched) ||
        matched.length !== recordings.length || matched.length < 4))) throw new Error("Unsupported reference set");
  const mode = (matched ? "inverse" : "fixed") + (comparison ? "-pair" : "");
  const proc = spawn(runtime, ["-I", "-B", worker, String(process.pid), String(recordings.length), pooling, mode], {
    env: {OMP_NUM_THREADS: "2", OPENBLAS_NUM_THREADS: "1"},
    stdio: ["pipe", "pipe", "ignore"],
  });
  let active = null;
  let stopped = false;
  // Node emits close after its stdio drains, including when the operating system refused spawn.
  const exited = new Promise(resolve => proc.once("close", resolve));
  function close() {
    if (stopped) return exited;
    stopped = true;
    proc.stdin.destroy();
    proc.kill("SIGKILL");
    if (active) {
      clearTimeout(active.timer);
      active.result?.fill(0);
      active.reject(new Error("Local voice conversion failed. Check the OpenVoice installation."));
      active = null;
    }
    return exited;
  }
  proc.on("error", close);
  proc.on("exit", close);
  proc.stdin.on("error", close);
  proc.stdout.on("error", close);
  proc.stdout.on("data", chunk => {
    try {
      const job = active;
      if (!job) return close();
      let cursor = 0;
      if (job.headerUsed < 4) {
        const n = Math.min(chunk.length, 4 - job.headerUsed);
        chunk.copy(job.header, job.headerUsed, 0, n);
        job.headerUsed += n;
        cursor += n;
        if (job.headerUsed < 4) return;
        const bytes = job.header.readUInt32LE();
        if (bytes % 4 || bytes > maxResult || (job.expected === null ? bytes < 4 : bytes !== job.expected)) return close();
        job.result = new Float32Array(bytes / 4);
      }
      const dest = new Uint8Array(job.result.buffer);
      if (chunk.length - cursor > dest.byteLength - job.used) return close();
      dest.set(chunk.subarray(cursor), job.used);
      job.used += chunk.length - cursor;
      if (job.used === dest.byteLength) {
        if (!job.result.every(x => Number.isFinite(x) && Math.abs(x) <= 1.00001)) return close();
        clearTimeout(job.timer);
        active = null;
        job.resolve({samples:job.result, sampleRate:24000});
      }
    } finally { chunk.fill(0); }
  });

  function exchange(op, audio, expected = null) {
    const {sampleRate, samples} = audio ?? {};
    if (stopped || active || !(samples instanceof Float32Array) ||
        !Number.isInteger(sampleRate) || sampleRate < 8000 || sampleRate > 48000 ||
        samples.length < sampleRate / 8 || samples.length > sampleRate * ({1:6,2:30,3:15,4:30}[op])) {
      return Promise.reject(new Error("Invalid local voice request"));
    }
    return new Promise((resolve, reject) => {
      const header = Buffer.alloc(12);
      header.writeUInt32LE(op, 0);
      header.writeUInt32LE(sampleRate, 4);
      header.writeUInt32LE(samples.length, 8);
      active = {resolve, reject, timer:setTimeout(close, 60000), expected,
        header:Buffer.alloc(4), headerUsed:0, used:0, result:null};
      proc.stdin.write(header);
      proc.stdin.write(Buffer.from(samples.buffer, samples.byteOffset, samples.byteLength));
    });
  }
  let calibrated = false;
  try {
    for (const recording of recordings) await exchange(1, recording, 0);
    if (matched) {
      for (const [i,audio] of matched.entries()) {
        const final = i === matched.length - 1;
        const reply = await exchange(3, audio, final ? 4 : 0);
        if (final) {
          if (![0,1].includes(reply.samples[0])) throw new Error("Invalid calibration response");
          calibrated = reply.samples[0] === 1;
        }
      }
    }
  } catch (error) {
    await close();
    throw error;
  }
  const extended = {convert:audio => exchange(2, audio), calibrated, close};
  if (comparison) extended.standard = {convert:audio => exchange(4, audio), calibrated:false, close};
  return extended;
}
