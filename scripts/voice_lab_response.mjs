// Matched-prompt spectral transfer. Classify frames by zero crossings and fit smooth response curves.
// Only derived filters survive enrollment. Long-term spectra can also capture room or microphone coloration.
const centres = [110,190,280,390,510,650,810,1000,1220,1460,1740,2060,2430,2850,3340,3910,4570,5320,6190,7180];
const taps = 97;
const radius = (taps - 1) / 2;
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

function median(values) {
  const sorted = values.toSorted((a,b) => a-b);
  return (sorted[Math.floor((sorted.length-1)/2)] + sorted[Math.floor(sorted.length/2)]) / 2;
}

function fitSharedCurve(curves, bands, output) {
  // Fit one text from the other texts. A room or vowel unique to one take
  // should not set the response on an unfamiliar sentence.
  const folds = curves.map((heldOut, k) => {
    const training = curves.filter((_, i) => i !== k);
    let energy = 0, agreement = 0;
    for (let i = 0; i < bands; i++) {
      const prediction = median(training.map(curve => curve[i]));
      energy += prediction ** 2;
      agreement += prediction * heldOut[i];
    }
    return {energy, agreement};
  });
  const slopes = folds.map(({energy, agreement}) => agreement / Math.max(energy, 1e-12));
  // With two prompts, retain the original conservative, bidirectional fit.
  const scale = clamp(curves.length === 2 ? Math.min(...slopes) : median(slopes), 0, 1);
  const improved = folds.filter(({energy, agreement}) =>
    (2 * scale * agreement - scale ** 2 * energy) / bands > 0.10);
  if (improved.length < Math.ceil(0.75 * curves.length)) return;
  for (let i = 0; i < bands; i++) output[i] = scale * median(curves.map(curve => curve[i]));
}

export function measureResponse({samples, sampleRate}) {
  const frame = Math.round(sampleRate * 0.030);
  const step = Math.round(sampleRate * 0.015);
  const window = Float64Array.from({length:frame}, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (frame - 1)));
  const coefficients = centres.map(f => [0.92, 1, 1.08].map(scale => 2 * Math.cos(2 * Math.PI * f * scale / sampleRate)));
  const voiced = new Float64Array(centres.length);
  const friction = new Float64Array(centres.length);
  let voicedWeight = 0, frictionWeight = 0;
  const work = new Float64Array(frame);
  let peak = 0;
  for (const value of samples) peak = Math.max(peak, Math.abs(value));
  try {
    for (let start = 0; start + frame <= samples.length; start += step) {
      let power = 0, crossings = 0;
      for (let i = 0; i < frame; i++) {
        work[i] = samples[start + i] * window[i];
        power += work[i] ** 2;
        if (i && (samples[start+i] > 0) !== (samples[start+i-1] > 0)) crossings++;
      }
      if (power < frame * Math.max(0.000001, peak ** 2 * 0.001)) continue;
      const weight = clamp((crossings * sampleRate / frame - 1450) / 2400, 0, 1);
      voicedWeight += 1 - weight;
      frictionWeight += weight;
      for (let b = 0; b < centres.length; b++) {
        if (centres[b] * 1.08 >= sampleRate / 2) continue;
        let band = 0;
        for (const coefficient of coefficients[b]) {
          let prev = 0, older = 0;
          for (let i = 0; i < frame; i++) {
            const current = work[i] + coefficient * prev - older;
            older = prev; prev = current;
          }
          band += Math.max(0, prev * prev + older * older - coefficient * prev * older);
        }
        const db = 10 * Math.log10(Math.max(0.00001, band / Math.max(0.00001, power * frame)));
        voiced[b] += db * (1 - weight);
        friction[b] += db * weight;
      }
    }
    return {voiced, friction, voicedWeight, frictionWeight, sampleRate};
  } finally { work.fill(0); }
}

function classFilter(pairs, key) {
  let limitHz = 8000;
  const weightKey = key + "Weight";
  const observations = [];
  for (const [target, source] of pairs) {
    const a = target[weightKey], b = source[weightKey];
    if (Math.min(a, b) < 3) continue;
    limitHz = Math.min(limitHz, target.sampleRate * 0.44, source.sampleRate * 0.44);
    observations.push(Float64Array.from(target[key], (value,i) => value/a - source[key][i]/b));
  }
  const fullBands = centres.filter(f => f < limitHz).length;
  const smoothed = new Float64Array(centres.length);
  if (observations.length >= 2) {
    const curves = observations.map(row => {
      const offset = row.slice(0,fullBands).reduce((sum,value) => sum+value,0) / fullBands;
      const curve = Float64Array.from(row, (v,i) => i >= fullBands ? 0 : clamp(
        0.25*row[Math.max(0,i-1)] + 0.50*v + 0.25*row[Math.min(fullBands-1,i+1)] - offset, -6,6));
      row.fill(0);
      return curve;
    });
    fitSharedCurve(curves, fullBands, smoothed);
    for (const curve of curves) curve.fill(0);
  }
  for (const row of observations) row.fill(0);
  // Windowed frequency sampling gives a bounded real, symmetric FIR at Kitten's output rate.
  const impulse = new Float64Array(taps);
  const grid = 256;
  let band = 0;
  for (let k = 0; k <= grid; k++) {
    const frequency = 12000 * k / grid;
    while (band + 1 < centres.length && frequency > centres[band+1]) band++;
    const next = Math.min(band+1, centres.length-1);
    const fraction = clamp((frequency - centres[band]) / Math.max(1, centres[next]-centres[band]), 0, 1);
    let db = smoothed[band] + fraction * (smoothed[next] - smoothed[band]);
    if (frequency > limitHz) db *= clamp(1-(frequency-limitHz)/1500, 0, 1);
    const gain = 10 ** (db / 20);
    const scale = (k === 0 || k === grid ? 0.5 : 1) * gain / grid;
    for (let j = 0; j < taps; j++) impulse[j] += scale * Math.cos(Math.PI*k*(j-radius)/grid);
  }
  for (let j = 0; j < taps; j++) impulse[j] *= 0.54 + 0.46*Math.cos(Math.PI*(j-radius)/radius);
  smoothed.fill(0);
  return impulse;
}

export function fitResponse(pairs) {
  return {voiced:classFilter(pairs, "voiced"), friction:classFilter(pairs, "friction")};
}

export function clearResponse(response) {
  response?.voiced.fill(0);
  response?.friction.fill(0);
}

export function applyResponse(audio, response) {
  if (audio.sampleRate !== 24000) throw new Error("Unsupported synthesis rate");
  const source = audio.samples;
  const out = new Float32Array(source.length);
  const frame = 240;
  let previous = 0, peak = 1;
  for (let start = 0; start < source.length; start += frame) {
    const end = Math.min(start + frame, source.length);
    let crossings = 0;
    for (let i = start + 1; i < end; i++) if ((source[i] > 0) !== (source[i-1] > 0)) crossings++;
    const next = clamp((crossings*24000/(end-start) - 1450)/2400, 0, 1);
    for (let i = start; i < end; i++) {
      const mix = previous + (next-previous)*(i-start)/(end-start);
      let value = 0;
      for (let j = Math.max(0,radius-i); j < Math.min(taps,source.length-i+radius); j++) {
        value += source[i+j-radius] * (response.voiced[j] + mix*(response.friction[j] - response.voiced[j]));
      }
      out[i] = value;
      peak = Math.max(peak, Math.abs(value));
    }
    previous = next;
  }
  if (peak > 1) for (let i = 0; i < out.length; i++) out[i] /= peak;
  source.fill(0);
  return {samples:out, sampleRate:audio.sampleRate};
}
