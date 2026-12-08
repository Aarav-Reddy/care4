// Used by the synthetic benchmark. Return a mono PCM WAV without changing its input clips.
function activeRms(samples, rate) {
  const width = Math.round(0.04 * rate);
  const powers = [];
  let peak = 0;
  for (let start = 0; start < samples.length; start += width) {
    const end = Math.min(start + width, samples.length);
    let sum = 0;
    for (let i = start; i < end; i++) {
      const x = samples[i];
      if (!Number.isFinite(x) || Math.abs(x) > 1.001) throw new Error("Invalid comparison sample");
      peak = Math.max(peak, Math.abs(x));
      sum += x * x;
    }
    powers.push({sum, count:end-start, mean:sum/(end-start)});
  }
  const threshold = Math.max(1e-10, 0.001 * Math.max(...powers.map(p => p.mean)));
  const active = powers.filter(p => p.mean >= threshold);
  if (!active.length) throw new Error("No audible speech in comparison");
  return {rms:Math.sqrt(active.reduce((a,p) => a+p.sum,0) / active.reduce((a,p) => a+p.count,0)), peak};
}

export function comparisonWave(clips) {
  const rate = 24000;
  if (!Array.isArray(clips) || ![3,5,7,9,11].includes(clips.length) || !clips.every(c =>
    c?.sampleRate === rate && c.samples instanceof Float32Array &&
    c.samples.length >= rate/8 && c.samples.length <= rate*30)) throw new Error("Expected three, five, seven, nine or eleven 24 kHz clips");
  const levels = clips.map(c => activeRms(c.samples, rate));
  // A single gain per clip preserves its dynamics. Limit every clip by the same peak margin.
  const level = Math.min(0.1, ...levels.map(c => 0.94*c.rms/c.peak));
  const gains = levels.map(c => level/c.rms);
  const pause = Math.round(rate*0.65);
  const frames = clips.reduce((sum,c) => sum+c.samples.length,(clips.length-1)*pause);
  const out = Buffer.alloc(44+2*frames);
  out.write("RIFF",0); out.writeUInt32LE(out.length-8,4); out.write("WAVEfmt ",8);
  out.writeUInt32LE(16,16); out.writeUInt16LE(1,20); out.writeUInt16LE(1,22);
  out.writeUInt32LE(rate,24); out.writeUInt32LE(2*rate,28); out.writeUInt16LE(2,32);
  out.writeUInt16LE(16,34); out.write("data",36); out.writeUInt32LE(2*frames,40);
  let offset = 44;
  for (const [index,clip] of clips.entries()) {
    for (const sample of clip.samples) {
      out.writeInt16LE(Math.round(32767*sample*gains[index]),offset);
      offset += 2;
    }
    if (index < clips.length-1) offset += 2*pause;
  }
  return {wav:out, gains, seconds:frames/rate};
}
