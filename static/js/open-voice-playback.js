"use strict";

// The model uses the same utterance events as the device voice. The shared
// controller owns the disclosure, exact text, pauses, and cancellation rules.
((root) => {
  const voice = Object.freeze({name: "Care4 local model", lang: "en-US", localService: true});
  const sampleRate = 24000;
  const maximumSamples = sampleRate * 120;

  class ModelUtterance extends EventTarget {
    constructor(text) {
      super();
      this.text = text;
    }
  }

  function create(window, allowedText, onFailure, setStatus = () => {}, style, planId) {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (typeof Context !== "function" || typeof window.Worker !== "function") return null;
    let context = null;
    let worker = null;
    let active = null;
    let paused = false;
    let failed = false;
    let deadline;
    let unlockDeadline;
    const checksPlan = typeof style === "string" && typeof planId === "string" &&
      /^(?:PLAIN|NON_RHOTIC|BROAD_A)\.(?:STANDARD|LONG)\.(?:CLEAR|SOFT_ENDING)$/u.test(style);

    async function checkStyle() {
      const path = window.location.pathname;
      if (!/^\/simulations\/sessions\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\/$/u.test(path)) {
        throw new Error("Invalid practice path");
      }
      const response = await window.fetch(path + "voice-delivery/", {mode: "same-origin", redirect: "error", cache: "no-store"});
      if (!response.ok) throw new Error("Voice permission unavailable");
      const current = await response.json();
      if (current.plan !== planId || current.style !== style) throw new Error("Voice permission changed");
    }

    function cancel() {
      window.clearTimeout(deadline);
      window.clearTimeout(unlockDeadline);
      const previous = active;
      active = null;
      paused = false;
      if (worker) {
        worker.terminate();
        worker = null;
      }
      if (previous?.source) {
        previous.source.onended = null;
        if (previous.started) previous.source.stop();
        previous.source.disconnect();
        previous.gain?.disconnect();
      }
      if (context) {
        const previousContext = context;
        context = null;
        previousContext.close().catch(() => {});
      }
    }

    function fail() {
      const utterance = active?.utterance;
      failed = true;
      cancel();
      utterance?.dispatchEvent(new Event("error"));
      onFailure();
    }

    function playWhenReady() {
      const job = active;
      if (paused || !job?.buffer || job.source || context?.state !== "running") return;
      try {
        job.source = context.createBufferSource();
        job.source.buffer = job.buffer;
        job.buffer = null;
        job.source.playbackRate.value = job.utterance.rate;
        job.gain = context.createGain();
        job.gain.gain.value = job.utterance.volume;
        job.source.connect(job.gain);
        job.gain.connect(context.destination);
        job.source.onended = () => {
          if (job !== active) return;
          job.source.disconnect();
          job.gain.disconnect();
          active = null;
          job.utterance.dispatchEvent(new Event("end"));
        };
        job.source.start();
        job.started = true;
        setStatus("Playing local synthetic speech.");
      } catch (_error) {
        fail();
      }
    }

    function resumeDevice() {
      const selectedContext = context;
      if (!selectedContext) return;
      window.clearTimeout(unlockDeadline);
      unlockDeadline = window.setTimeout(() => {
        if (selectedContext === context && !paused && context.state !== "running") fail();
      }, 15000);
      selectedContext.resume().then(() => {
        if (selectedContext === context && selectedContext.state === "running") {
          window.clearTimeout(unlockDeadline);
          playWhenReady();
        }
      }).catch(() => {
        if (selectedContext === context) fail();
      });
    }

    function activate() {
      if (failed) throw new Error("Local model unavailable");
      context = new Context();
      // Unlock audio in the Play event before inference or a planned delay.
      resumeDevice();
    }

    function speak(utterance) {
      if (!context || active || failed || !allowedText.has(utterance.text)) {
        throw new Error("Local speech request unavailable");
      }
      const job = {utterance, buffer: null, source: null, gain: null};
      active = job;
      try {
        if (!worker) worker = new window.Worker("/local-voice/worker.js", {type: "module"});
        const selectedWorker = worker;
        const failCurrent = () => {
          if (worker === selectedWorker && active === job) fail();
        };
        worker.onerror = failCurrent;
        worker.onmessageerror = failCurrent;
        // The first turn includes loading the weights and compiling the runtime.
        deadline = window.setTimeout(failCurrent, 180000);
        const useStyle = checksPlan && utterance.text !== root.Care4SyntheticSpeechCore?.AUDIBLE_DISCLOSURE;
        job.checkOnResume = useStyle;
        worker.onmessage = async (event) => {
          if (worker !== selectedWorker || active !== job || job.buffer || job.source) return;
          const {samples, sampleRate: returnedRate} = event.data || {};
          if (returnedRate !== sampleRate || !(samples instanceof Float32Array) ||
              !samples.length || samples.length > maximumSamples || !samples.every(Number.isFinite)) {
            fail();
            return;
          }
          try {
            if (useStyle) await checkStyle();
            if (worker !== selectedWorker || active !== job) return;
            window.clearTimeout(deadline);
            job.buffer = context.createBuffer(1, samples.length, sampleRate);
            job.buffer.copyToChannel(samples, 0);
            playWhenReady();
          } catch (_error) {
            failCurrent();
          }
        };
        setStatus("The local model is preparing speech on this device.");
        if (useStyle) {
          checkStyle().then(() => {
            if (worker === selectedWorker && active === job) worker.postMessage({text: utterance.text, style});
          }).catch(failCurrent);
        } else {
          worker.postMessage({text: utterance.text});
        }
      } catch (_error) {
        fail();
      }
    }

    return {
      activate,
      release: cancel,
      Utterance: ModelUtterance,
      synthesis: {
        getVoices: () => failed ? [] : [voice],
        speak,
        cancel,
        pause() {
          paused = true;
          const selectedContext = context;
          if (selectedContext) selectedContext.suspend().catch(() => {
            if (selectedContext === context) fail();
          });
        },
        resume() {
          const job = active;
          if (job?.checkOnResume) {
            checkStyle().then(() => {
              if (active !== job) return;
              paused = false;
              resumeDevice();
            }).catch(() => { if (active === job) fail(); });
          } else {
            paused = false;
            resumeDevice();
          }
        },
      },
    };
  }

  root.Care4OpenVoicePlayback = Object.freeze({create});
})(typeof globalThis === "object" ? globalThis : this);
