// Only two validated, separately consented readings enter this local child process.
import {spawn} from "node:child_process";
import {fileURLToPath} from "node:url";

const interpreter = fileURLToPath(new URL("../.care4/voice-models/reference-runtime/bin/python", import.meta.url));
const program = fileURLToPath(new URL("./voice_accent_classifier.py", import.meta.url));
const labels = ["England", "United States", "Canada", "Australia", "India", "Scotland", "Ireland", "Africa",
  "Malaysia", "New Zealand", "South Atlantic", "Bermuda", "Philippines", "Hong Kong", "Wales", "Singapore"];
const unavailable = readings => ({status:"unavailable", readings, reason:"The local CommonAccent model is unavailable."});

export function compareReferenceWinners(first, second) {
  for (const n of [first, second]) {
    if (!Number.isInteger(n) || (n !== 255 && (n < 0 || n >= labels.length))) return unavailable(2);
  }
  if (first === 255 || second === 255) return {status:"uncertain", readings:2,
    reason:"At least one reading did not separate a reference group clearly."};
  if (first !== second) return {status:"uncertain", readings:2,
    reason:"The two readings matched different reference groups."};
  return {status:"match", readings:2, label:labels[first],
    reason:"Both readings were closest to the same group in the model's reference recordings."};
}

export async function classifyAccentReferences(recordings) {
  if (!Array.isArray(recordings) || recordings.length > 2) throw new Error("Invalid readings");
  for (const {samples, sampleRate} of recordings) {
    if (!(samples instanceof Float32Array) || !Number.isInteger(sampleRate) || sampleRate < 8000 || sampleRate > 48000 ||
        samples.length < sampleRate / 8 || samples.length > sampleRate * 6 ||
        !samples.every(x => Number.isFinite(x) && Math.abs(x) <= 1)) throw new Error("Invalid reading");
  }
  if (recordings.length !== 2 || recordings.some(r => r.samples.length < r.sampleRate / 2)) {
    return {status:"uncertain", readings:recordings.length, reason:"The comparison requires two confirmed readings of sufficient length."};
  }
  const output = Buffer.alloc(2);
  const bytes = Buffer.alloc(16 + recordings.reduce((n, r) => n + 4 * r.samples.length, 0));
  let offset = 0;
  for (const {samples, sampleRate} of recordings) {
    bytes.writeUInt32LE(sampleRate, offset);
    bytes.writeUInt32LE(samples.length, offset + 4);
    offset += 8;
    for (const value of samples) { bytes.writeFloatLE(value, offset); offset += 4; }
  }
  const child = spawn(interpreter, ["-I", "-B", program, String(process.pid)], {
    env:{OMP_NUM_THREADS:"2", OPENBLAS_NUM_THREADS:"1", HF_HUB_OFFLINE:"1", HF_HUB_DISABLE_TELEMETRY:"1"},
    stdio:["pipe", "pipe", "ignore"],
  });
  return new Promise(resolve => {
    let received = 0, finished = false;
    const timer = setTimeout(() => finish(unavailable(2)), 50000);
    function finish(result) {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      child.stdin.destroy();
      child.kill("SIGKILL");
      bytes.fill(0);
      output.fill(0);
      resolve(result);
    }
    child.on("error", () => finish(unavailable(2)));
    child.stdin.on("error", () => finish(unavailable(2)));
    child.stdout.on("error", () => finish(unavailable(2)));
    child.stdout.on("data", chunk => {
      if (chunk.length + received > 2) return finish(unavailable(2));
      chunk.copy(output, received);
      received += chunk.length;
    });
    child.on("close", code => finish(code === 0 && received === 2 ?
      compareReferenceWinners(output[0], output[1]) : unavailable(2)));
    // Keep stdin open after writing. The Python watchdog exits when the owner disconnects.
    child.stdin.write(bytes, () => bytes.fill(0));
  });
}
