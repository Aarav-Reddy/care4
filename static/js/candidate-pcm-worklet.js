"use strict";

// Candidate dictation allows twelve seconds. The standalone voice lab requests four and in-app practice requests six. Output stays silent.
class CandidateMicrophoneSamples extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const requested = options?.processorOptions?.maxSeconds;
    const seconds = requested === 4 || requested === 6 ? requested : 12;
    this.samples = new Float32Array(seconds * 16000);
    this.used = 0;
    this.ratio = sampleRate / 16000;
    this.remaining = this.ratio;
    this.sum = 0;
    this.port.onmessage = ({data}) => { if (data === "finish") this.finish(); };
  }

  finish() {
    if (!this.samples) return;
    const clip = this.used === this.samples.length ? this.samples : this.samples.slice(0, this.used);
    if (clip !== this.samples) this.samples.fill(0);
    this.port.postMessage(clip, [clip.buffer]);
    this.samples = null;
  }

  process(inputs) {
    if (!this.samples || sampleRate < 16000 || sampleRate > 192000) return false;
    const channel = inputs[0]?.[0];
    if (channel) {
      // Average each output interval in the native stream. Carry partial intervals
      // across render quanta, including fractional intervals at 44.1 kHz.
      for (let index = 0; index < channel.length && this.used < this.samples.length; index++) {
        let width = 1;
        while (width > 0 && this.used < this.samples.length) {
          const take = Math.min(width, this.remaining);
          this.sum += channel[index] * take;
          this.remaining -= take;
          width -= take;
          if (this.remaining <= 1e-9) {
            const sample = this.sum / this.ratio;
            // Native resampling can overshoot full scale near a sharp transient.
            // Preserve invalid values as a failed clip for the caller to discard.
            this.samples[this.used++] = Number.isFinite(sample) && Math.abs(sample) <= 2
              ? Math.max(-1, Math.min(1, sample)) : NaN;
            this.sum = 0;
            this.remaining = this.ratio;
          }
        }
      }
      if (this.used === this.samples.length) this.finish();
    }
    return this.samples !== null;
  }
}

registerProcessor("care4-candidate-microphone", CandidateMicrophoneSamples);
