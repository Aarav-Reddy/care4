"use strict";

/*
 * Pure, bounded routine-capture state machine.
 *
 * Browser constructors and all mutable UI effects are injected so the same
 * race and cleanup logic can be exercised by Node's built-in test runner.
 */
((root, factory) => {
  const api = factory();
  if (typeof module === "object" && module !== null && module.exports) {
    module.exports = api;
  }
  root.Care4RoutineCaptureCore = api;
})(typeof globalThis === "object" ? globalThis : this, () => {
  const STATES = Object.freeze({
    DISCARDED: "DISCARDED",
    FAILED: "FAILED",
    IDLE: "IDLE",
    READY_FOR_REVIEW: "READY_FOR_REVIEW",
    RECORDING: "RECORDING",
    REQUESTING_PERMISSION: "REQUESTING_PERMISSION",
    STOPPING: "STOPPING",
  });
  const MAX_MEDIA_BYTES = 15 * 1024 * 1024;
  const MAX_DURATION_MS = 120_000;
  const MEDIA_TIMESLICE_MS = 1000;
  const STOP_FINALIZATION_WATCHDOG_MS = 5000;

  function createRoutineCapture(options) {
    const getUserMedia = options.getUserMedia;
    const createRecorder = options.createRecorder;
    const createBlob = options.createBlob;
    const createFile = options.createFile;
    const transferFile = options.transferFile;
    const attachFiles = options.attachFiles;
    const clearFile = options.clearFile;
    const timers = options.timers;
    const requestedConstraints = options.mediaConstraints;
    const mediaConstraints = Object.freeze(
      requestedConstraints && requestedConstraints.video === true
        ? {audio: true, video: true}
        : {audio: true, video: false},
    );
    const defaultMediaType = mediaConstraints.video
      ? "video/webm"
      : "audio/webm";
    const onState =
      typeof options.onState === "function" ? options.onState : () => {};
    if (
      typeof getUserMedia !== "function" ||
      typeof createRecorder !== "function" ||
      typeof createBlob !== "function" ||
      typeof createFile !== "function" ||
      typeof transferFile !== "function" ||
      typeof attachFiles !== "function" ||
      typeof clearFile !== "function" ||
      !timers ||
      typeof timers.setTimeout !== "function" ||
      typeof timers.clearTimeout !== "function"
    ) {
      return null;
    }

    let state = STATES.IDLE;
    let generation = 0;
    let recorder = null;
    let stream = null;
    let chunks = [];
    let cumulativeBytes = 0;
    let durationTimer = null;
    let stopWatchdogTimer = null;
    let confirmed = false;
    let hasAttachedFile = false;
    let lastMessage = "Not recording";

    const snapshot = () =>
      Object.freeze({
        confirmed,
        hasAttachedFile,
        message: lastMessage,
        state,
      });
    const publish = (nextState, message) => {
      state = nextState;
      lastMessage = message;
      onState(snapshot());
    };
    const clearDurationTimer = () => {
      const identifier = durationTimer;
      durationTimer = null;
      if (identifier === null) return true;
      try {
        timers.clearTimeout(identifier);
        return true;
      } catch (_error) {
        return false;
      }
    };
    const clearStopWatchdog = () => {
      const identifier = stopWatchdogTimer;
      stopWatchdogTimer = null;
      if (identifier === null) return true;
      try {
        timers.clearTimeout(identifier);
        return true;
      } catch (_error) {
        return false;
      }
    };
    const clearTimers = () => {
      const durationCleared = clearDurationTimer();
      const watchdogCleared = clearStopWatchdog();
      return durationCleared && watchdogCleared;
    };
    const stopTracks = (candidateStream) => {
      if (!candidateStream || typeof candidateStream.getTracks !== "function") {
        return true;
      }
      let tracks;
      try {
        tracks = candidateStream.getTracks();
      } catch (_error) {
        return false;
      }
      let stopped = Array.isArray(tracks);
      for (const track of Array.isArray(tracks) ? tracks : []) {
        try {
          if (track && typeof track.stop === "function") track.stop();
          else stopped = false;
        } catch (_error) {
          stopped = false;
        }
      }
      return stopped;
    };
    const clearAttachedFile = () => {
      try {
        clearFile();
        hasAttachedFile = false;
        return true;
      } catch (_error) {
        hasAttachedFile = true;
        return false;
      }
    };
    const stopRecorder = (candidateRecorder) => {
      if (
        !candidateRecorder ||
        candidateRecorder.state === "inactive" ||
        typeof candidateRecorder.stop !== "function"
      ) {
        return true;
      }
      try {
        candidateRecorder.stop();
        return true;
      } catch (_error) {
        // The generation guard prevents any stale event from attaching content.
        return false;
      }
    };

    const release = ({stopActiveRecorder = true} = {}) => {
      const oldRecorder = recorder;
      const oldStream = stream;
      recorder = null;
      stream = null;
      const timersCleared = clearTimers();
      const recorderStopped =
        !stopActiveRecorder || stopRecorder(oldRecorder);
      const tracksStopped = stopTracks(oldStream);
      return timersCleared && recorderStopped && tracksStopped;
    };

    const invalidateAndDiscard = (nextState, message) => {
      generation += 1;
      chunks = [];
      cumulativeBytes = 0;
      confirmed = false;
      const fileCleared = clearAttachedFile();
      const mediaReleased = release();
      publish(
        fileCleared && mediaReleased ? nextState : STATES.FAILED,
        fileCleared && mediaReleased
          ? message
          : "The browser could not completely clear local capture resources. Do not submit; reload the page.",
      );
      return fileCleared && mediaReleased;
    };

    const fail = (message) => {
      invalidateAndDiscard(STATES.FAILED, message);
      return false;
    };

    const finalize = (operation, activeRecorder, activeStream) => {
      if (
        operation !== generation ||
        recorder !== activeRecorder ||
        stream !== activeStream ||
        state !== STATES.STOPPING
      ) {
        return false;
      }
      if (!clearTimers()) {
        return fail(
          "The browser could not cancel a local capture timer safely. The capture was discarded; reload before continuing.",
        );
      }
      if (chunks.length === 0 || cumulativeBytes === 0) {
        return fail(
          "No media was captured. The local capture was discarded; try again or use manual annotation.",
        );
      }
      try {
        const rawType =
          typeof activeRecorder.mimeType === "string"
            ? activeRecorder.mimeType
            : "";
        const mediaType = (rawType || defaultMediaType).split(";", 1)[0];
        const extension = mediaType.includes("mp4")
          ? "mp4"
          : mediaType.includes("ogg")
            ? "ogg"
            : "webm";
        const blob = createBlob(chunks.slice(), {type: mediaType});
        if (
          !blob ||
          !Number.isSafeInteger(blob.size) ||
          blob.size <= 0 ||
          blob.size > MAX_MEDIA_BYTES
        ) {
          return fail(
            "The local capture could not be bounded safely and was discarded.",
          );
        }
        const file = createFile(
          [blob],
          `routine-capture.${extension}`,
          {type: mediaType},
        );
        if (
          !file ||
          !Number.isSafeInteger(file.size) ||
          file.size !== blob.size
        ) {
          throw new TypeError("browser File construction was inconsistent");
        }
        const files = transferFile(file);
        if (!files) {
          throw new TypeError("browser DataTransfer produced no file list");
        }
        attachFiles(files);
        hasAttachedFile = true;
      } catch (_error) {
        return fail(
          "The browser could not prepare the local capture safely. It was discarded.",
        );
      }
      chunks = [];
      cumulativeBytes = 0;
      recorder = null;
      stream = null;
      if (!stopTracks(activeStream)) {
        return fail(
          "The browser did not release every media track. The prepared capture was discarded.",
        );
      }
      // Retire every listener closure from this recorder before exposing the
      // attached file. Late recorder/stream events can no longer invalidate or
      // replace a successfully finalized capture.
      generation += 1;
      publish(
        STATES.READY_FOR_REVIEW,
        "Recording stopped. Review every attestation before upload.",
      );
      return true;
    };

    const onData = (operation, event) => {
      if (
        operation !== generation ||
        (state !== STATES.RECORDING && state !== STATES.STOPPING) ||
        !event ||
        !event.data
      ) {
        return;
      }
      const size = event.data.size;
      if (!Number.isSafeInteger(size) || size < 0) {
        fail("The browser returned invalid media data. The capture was discarded.");
        return;
      }
      if (size === 0) return;
      if (
        cumulativeBytes > MAX_MEDIA_BYTES - size ||
        cumulativeBytes + size > MAX_MEDIA_BYTES
      ) {
        fail(
          "Recording exceeded the 15 MiB local limit and was discarded. Use a shorter capture or manual annotation.",
        );
        return;
      }
      chunks.push(event.data);
      cumulativeBytes += size;
    };

    const handleStreamFailure = (operation) => {
      if (
        operation === generation &&
        (state === STATES.REQUESTING_PERMISSION ||
          state === STATES.RECORDING)
      ) {
        fail(
          "The browser media stream ended unexpectedly. The capture was discarded.",
        );
      }
    };

    const attachEvent = (target, name, callback) => {
      if (target && typeof target.addEventListener === "function") {
        target.addEventListener(name, callback);
      }
    };

    async function start() {
      if (
        state === STATES.REQUESTING_PERMISSION ||
        state === STATES.RECORDING ||
        state === STATES.STOPPING
      ) {
        return false;
      }
      generation += 1;
      const operation = generation;
      confirmed = false;
      chunks = [];
      cumulativeBytes = 0;
      if (!clearAttachedFile()) {
        publish(
          STATES.FAILED,
          "The browser could not clear a prior local capture. Reload before continuing.",
        );
        return false;
      }
      if (!clearTimers()) {
        publish(
          STATES.FAILED,
          "The browser could not clear a prior local capture timer. Reload before continuing.",
        );
        return false;
      }
      publish(
        STATES.REQUESTING_PERMISSION,
        mediaConstraints.video
          ? "Waiting for explicit browser camera and microphone permission."
          : "Waiting for explicit browser microphone permission; camera access is not requested.",
      );

      let candidateStream;
      try {
        candidateStream = await getUserMedia(mediaConstraints);
      } catch (_error) {
        if (operation !== generation) return false;
        return fail(
          "Browser capture permission was unavailable. Use manual structured annotation.",
        );
      }
      if (
        operation !== generation ||
        state !== STATES.REQUESTING_PERMISSION
      ) {
        if (!stopTracks(candidateStream)) {
          fail(
            "A late browser media stream could not be stopped safely. Reload before continuing.",
          );
        }
        return false;
      }
      if (
        !candidateStream ||
        typeof candidateStream.getTracks !== "function"
      ) {
        stopTracks(candidateStream);
        return fail(
          "The browser returned an invalid media stream. Use manual structured annotation.",
        );
      }
      stream = candidateStream;
      attachEvent(candidateStream, "inactive", () =>
        handleStreamFailure(operation),
      );
      let tracks;
      try {
        tracks = candidateStream.getTracks();
      } catch (_error) {
        return fail(
          "The browser returned an unreadable media stream. Use manual structured annotation.",
        );
      }
      if (!Array.isArray(tracks) || tracks.length === 0) {
        return fail(
          "The browser returned no active media tracks. Use manual structured annotation.",
        );
      }
      for (const track of tracks) {
        attachEvent(track, "ended", () => handleStreamFailure(operation));
      }

      let activeRecorder;
      try {
        activeRecorder = createRecorder(candidateStream);
      } catch (_error) {
        return fail(
          "The browser could not create a bounded recorder. Use manual structured annotation.",
        );
      }
      if (operation !== generation || state !== STATES.REQUESTING_PERMISSION) {
        const recorderStopped = stopRecorder(activeRecorder);
        const tracksStopped = stopTracks(candidateStream);
        if (!recorderStopped || !tracksStopped) {
          fail(
            "Replaced browser media resources could not be stopped safely. Reload before continuing.",
          );
        }
        return false;
      }
      recorder = activeRecorder;
      attachEvent(activeRecorder, "dataavailable", (event) =>
        onData(operation, event),
      );
      attachEvent(activeRecorder, "error", () => {
        if (operation === generation) {
          fail("The browser recorder failed. The local capture was discarded.");
        }
      });
      attachEvent(activeRecorder, "stop", () =>
        finalize(operation, activeRecorder, candidateStream),
      );
      try {
        // Request bounded periodic chunks so cumulativeBytes can enforce the
        // client-side limit during recording rather than only after Stop.
        activeRecorder.start(MEDIA_TIMESLICE_MS);
      } catch (_error) {
        return fail(
          "The browser recorder could not start. Use manual structured annotation.",
        );
      }
      if (activeRecorder.state !== "recording") {
        return fail(
          "The browser recorder did not enter its recording state. Use manual structured annotation.",
        );
      }
      if (operation !== generation || state !== STATES.REQUESTING_PERMISSION) {
        const recorderStopped = stopRecorder(activeRecorder);
        const tracksStopped = stopTracks(candidateStream);
        if (!recorderStopped || !tracksStopped) {
          fail(
            "Cancelled browser media resources could not be stopped safely. Reload before continuing.",
          );
        }
        return false;
      }
      publish(
        STATES.RECORDING,
        "Recording active — maximum 120 seconds and 15 MiB",
      );
      try {
        const identifier = timers.setTimeout(() => {
          if (durationTimer === identifier) durationTimer = null;
          if (operation === generation && state === STATES.RECORDING) stop();
        }, MAX_DURATION_MS);
        if (identifier === null || identifier === undefined) {
          throw new TypeError("duration timer returned no handle");
        }
        durationTimer = identifier;
      } catch (_error) {
        durationTimer = null;
        return fail(
          "The browser could not enforce the recording duration limit. Capture discarded.",
        );
      }
      return true;
    }

    function stop() {
      if (state === STATES.REQUESTING_PERMISSION) {
        invalidateAndDiscard(
          STATES.DISCARDED,
          "Permission request cancelled; any late stream will be stopped.",
        );
        return true;
      }
      if (state === STATES.STOPPING) return true;
      if (state !== STATES.RECORDING || !recorder) return false;
      const operation = generation;
      const activeRecorder = recorder;
      if (!clearDurationTimer()) {
        return fail(
          "The browser could not cancel the recording duration timer safely. Capture discarded.",
        );
      }
      publish(STATES.STOPPING, "Stopping local recording safely.");
      try {
        const identifier = timers.setTimeout(() => {
          if (stopWatchdogTimer !== identifier) return;
          stopWatchdogTimer = null;
          if (
            operation === generation &&
            state === STATES.STOPPING &&
            recorder === activeRecorder
          ) {
            fail(
              "The browser did not finish stopping the local recording within 5 seconds. The capture was discarded; use manual annotation or try again.",
            );
          }
        }, STOP_FINALIZATION_WATCHDOG_MS);
        if (identifier === null || identifier === undefined) {
          throw new TypeError("stop watchdog returned no handle");
        }
        stopWatchdogTimer = identifier;
      } catch (_error) {
        stopWatchdogTimer = null;
        return fail(
          "The browser could not enforce bounded recording finalization. The capture was discarded.",
        );
      }
      try {
        activeRecorder.stop();
      } catch (_error) {
        return fail("The browser recorder could not stop safely. Capture discarded.");
      }
      return state !== STATES.FAILED;
    }

    function discard() {
      if (state === STATES.DISCARDED && !hasAttachedFile) return true;
      return invalidateAndDiscard(
        STATES.DISCARDED,
        "Not recording; local capture discarded.",
      );
    }

    function confirmSubmission(externalFilePresent = false) {
      if (
        state === STATES.FAILED ||
        state === STATES.REQUESTING_PERMISSION ||
        state === STATES.RECORDING ||
        state === STATES.STOPPING
      ) {
        return false;
      }
      if (!hasAttachedFile && externalFilePresent !== true) return false;
      confirmed = true;
      publish(state, "Upload confirmation submitted; server validation remains authoritative.");
      return true;
    }

    function lifecycleCancel() {
      if (confirmed) return false;
      return discard();
    }

    publish(STATES.IDLE, "Not recording");
    return Object.freeze({
      confirmSubmission,
      destroy: lifecycleCancel,
      discard,
      getSnapshot: snapshot,
      lifecycleCancel,
      start,
      stop,
    });
  }

  return Object.freeze({
    MAX_DURATION_MS,
    MAX_MEDIA_BYTES,
    MEDIA_TIMESLICE_MS,
    STOP_FINALIZATION_WATCHDOG_MS,
    STATES,
    createRoutineCapture,
  });
});
