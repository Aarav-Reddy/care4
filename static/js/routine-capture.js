"use strict";

(() => {
  const core = window.Care4RoutineCaptureCore;
  const start = document.querySelector("#record-start");
  const stop = document.querySelector("#record-stop");
  const discard = document.querySelector("#record-discard");
  const status = document.querySelector("#recording-status");
  const form = document.querySelector("#capture-form");
  const workspace = document.querySelector("#capture-workspace");
  if (!core || !start || !stop || !discard || !status || !form || !workspace) return;
  const fileInput = form.querySelector('input[type="file"]');
  if (
    !fileInput ||
    !navigator.mediaDevices ||
    typeof navigator.mediaDevices.getUserMedia !== "function" ||
    typeof window.MediaRecorder !== "function" ||
    typeof window.DataTransfer !== "function" ||
    typeof window.Blob !== "function" ||
    typeof window.File !== "function"
  ) {
    start.disabled = true;
    status.textContent =
      "Browser capture unavailable. Use manual structured annotation.";
    return;
  }

  const capture = core.createRoutineCapture({
    mediaConstraints:
      workspace.dataset.captureMode === "VIDEO_RECORDING"
        ? {audio: true, video: true}
        : {audio: true, video: false},
    getUserMedia: (constraints) =>
      navigator.mediaDevices.getUserMedia(constraints),
    createRecorder: (stream) => new window.MediaRecorder(stream),
    createBlob: (chunks, options) => new window.Blob(chunks, options),
    createFile: (chunks, name, options) =>
      new window.File(chunks, name, options),
    transferFile: (file) => {
      const transfer = new window.DataTransfer();
      transfer.items.add(file);
      return transfer.files;
    },
    attachFiles: (files) => {
      fileInput.files = files;
    },
    clearFile: () => {
      fileInput.value = "";
    },
    timers: {
      clearTimeout: (identifier) => window.clearTimeout(identifier),
      setTimeout: (callback, delay) => window.setTimeout(callback, delay),
    },
    onState: (snapshot) => {
      status.textContent = snapshot.message;
      const active = snapshot.state === core.STATES.RECORDING;
      status.classList.toggle("recording-indicator", active);
      start.disabled =
        snapshot.state === core.STATES.REQUESTING_PERMISSION ||
        snapshot.state === core.STATES.RECORDING ||
        snapshot.state === core.STATES.STOPPING;
      stop.disabled =
        snapshot.state !== core.STATES.REQUESTING_PERMISSION &&
        snapshot.state !== core.STATES.RECORDING &&
        snapshot.state !== core.STATES.STOPPING;
      discard.disabled =
        snapshot.state === core.STATES.IDLE ||
        (snapshot.state === core.STATES.DISCARDED &&
          !snapshot.hasAttachedFile);
    },
  });
  if (!capture) {
    start.disabled = true;
    status.textContent =
      "Browser capture unavailable. Use manual structured annotation.";
    return;
  }

  start.addEventListener("click", () => {
    // The core enters REQUESTING_PERMISSION synchronously before awaiting.
    void capture.start();
  });
  stop.addEventListener("click", () => capture.stop());
  discard.addEventListener("click", () => capture.discard());
  form.addEventListener("submit", (event) => {
    if (!capture.confirmSubmission(Boolean(fileInput.files?.length))) {
      event.preventDefault();
      status.textContent =
        "Stop and review a bounded recording before confirming upload.";
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) capture.lifecycleCancel();
  });
  window.addEventListener("pagehide", () => capture.lifecycleCancel());
  window.addEventListener("beforeunload", () => capture.lifecycleCancel());
})();
