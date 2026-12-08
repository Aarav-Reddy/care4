"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const core = require("../../static/js/routine-capture-core.js");

class FakeEventTarget {
  constructor() {
    this.listeners = new Map();
  }

  addEventListener(name, callback) {
    const callbacks = this.listeners.get(name) || [];
    callbacks.push(callback);
    this.listeners.set(name, callbacks);
  }

  emit(name, event = {}) {
    for (const callback of [...(this.listeners.get(name) || [])]) {
      callback(event);
    }
  }
}

class FakeTrack extends FakeEventTarget {
  constructor() {
    super();
    this.stopCount = 0;
  }

  stop() {
    this.stopCount += 1;
  }
}

class FakeStream extends FakeEventTarget {
  constructor(trackCount = 2) {
    super();
    this.tracks = Array.from({length: trackCount}, () => new FakeTrack());
  }

  getTracks() {
    return this.tracks;
  }
}

class FakeRecorder extends FakeEventTarget {
  constructor(stream) {
    super();
    this.stream = stream;
    this.state = "inactive";
    this.mimeType = "video/webm;codecs=vp8";
    this.startCount = 0;
    this.startTimeslices = [];
    this.stopCount = 0;
  }

  start(timeslice) {
    this.startCount += 1;
    this.startTimeslices.push(timeslice);
    this.state = "recording";
  }

  stop() {
    this.stopCount += 1;
    if (this.state === "inactive") return;
    this.state = "inactive";
    this.emit("stop");
  }

  data(size) {
    this.emit("dataavailable", {data: {size}});
  }
}

class FakeTimers {
  constructor() {
    this.nextId = 1;
    this.pending = new Map();
    this.delays = [];
    this.cleared = [];
  }

  setTimeout(callback, delay) {
    const identifier = this.nextId++;
    this.pending.set(identifier, {callback, delay});
    this.delays.push(delay);
    return identifier;
  }

  clearTimeout(identifier) {
    this.pending.delete(identifier);
    this.cleared.push(identifier);
  }

  runNext() {
    const entry = [...this.pending.entries()][0];
    assert.ok(entry, "expected a pending timer");
    this.pending.delete(entry[0]);
    entry[1].callback();
  }

  runDelay(delay) {
    const entry = [...this.pending.entries()].find(
      ([, item]) => item.delay === delay,
    );
    assert.ok(entry, `expected a pending ${delay} ms timer`);
    this.pending.delete(entry[0]);
    entry[1].callback();
  }
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return {promise, reject, resolve};
}

function harness(overrides = {}) {
  const streams = [];
  const recorders = [];
  const states = [];
  const timers = overrides.timers || new FakeTimers();
  const attached = [];
  const requestedConstraints = [];
  let clearCount = 0;
  const getUserMedia =
    overrides.getUserMedia ||
    (async (constraints) => {
      requestedConstraints.push(constraints);
      const stream = new FakeStream();
      streams.push(stream);
      return stream;
    });
  const capture = core.createRoutineCapture({
    getUserMedia,
    mediaConstraints: overrides.mediaConstraints,
    createRecorder:
      overrides.createRecorder ||
      ((stream) => {
        const recorder = new FakeRecorder(stream);
        recorders.push(recorder);
        return recorder;
      }),
    createBlob:
      overrides.createBlob ||
      ((chunks, options) => ({
        size: chunks.reduce((total, chunk) => total + chunk.size, 0),
        type: options.type,
      })),
    createFile:
      overrides.createFile ||
      ((chunks, name, options) => ({
        chunks,
        name,
        size: chunks.reduce((total, chunk) => total + chunk.size, 0),
        type: options.type,
      })),
    transferFile:
      overrides.transferFile ||
      ((file) => Object.freeze([file])),
    attachFiles:
      overrides.attachFiles ||
      ((files) => {
        attached.push(files);
      }),
    clearFile:
      overrides.clearFile ||
      (() => {
        clearCount += 1;
      }),
    timers: {
      clearTimeout: timers.clearTimeout.bind(timers),
      setTimeout: timers.setTimeout.bind(timers),
    },
    onState: (state) => states.push(state),
  });
  return {
    attached,
    capture,
    get clearCount() {
      return clearCount;
    },
    recorders,
    requestedConstraints,
    states,
    streams,
    timers,
  };
}

function assertEveryTrackStopped(stream) {
  for (const track of stream.getTracks()) assert.ok(track.stopCount > 0);
}

test("capture defaults to microphone only and video requires explicit constraints", async () => {
  const audio = harness();
  assert.equal(await audio.capture.start(), true);
  assert.deepEqual(audio.requestedConstraints, [{audio: true, video: false}]);
  audio.capture.discard();

  const requested = [];
  const video = harness({
    getUserMedia: async (constraints) => {
      requested.push(constraints);
      return new FakeStream();
    },
    mediaConstraints: {audio: true, video: true},
  });
  assert.equal(await video.capture.start(), true);
  assert.deepEqual(requested, [{audio: true, video: true}]);
  video.capture.discard();
});

test("rapid double Start creates only one permission request and recorder", async () => {
  const permission = deferred();
  let requests = 0;
  const subject = harness({
    getUserMedia: () => {
      requests += 1;
      return permission.promise;
    },
  });
  const first = subject.capture.start();
  const second = subject.capture.start();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.REQUESTING_PERMISSION);
  assert.equal(requests, 1);
  assert.equal(await second, false);
  const stream = new FakeStream();
  permission.resolve(stream);
  assert.equal(await first, true);
  assert.equal(subject.recorders.length, 1);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.RECORDING);
});

test("late permission resolution after discard stops every track and attaches nothing", async () => {
  const permission = deferred();
  const subject = harness({getUserMedia: () => permission.promise});
  const start = subject.capture.start();
  subject.capture.discard();
  const stream = new FakeStream();
  permission.resolve(stream);
  assert.equal(await start, false);
  assertEveryTrackStopped(stream);
  assert.equal(subject.recorders.length, 0);
  assert.equal(subject.attached.length, 0);
  assert.equal(subject.timers.pending.size, 0);
});

test("late permission resolution after navigation stops every track", async () => {
  const permission = deferred();
  const subject = harness({getUserMedia: () => permission.promise});
  const start = subject.capture.start();
  subject.capture.lifecycleCancel();
  const stream = new FakeStream();
  permission.resolve(stream);
  await start;
  assertEveryTrackStopped(stream);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.DISCARDED);
});

test("a newer Start cannot be revived or replaced by an older permission result", async () => {
  const firstPermission = deferred();
  const secondPermission = deferred();
  let request = 0;
  const subject = harness({
    getUserMedia: () => {
      request += 1;
      return request === 1 ? firstPermission.promise : secondPermission.promise;
    },
  });
  const firstStart = subject.capture.start();
  subject.capture.discard();
  const secondStart = subject.capture.start();
  const oldStream = new FakeStream();
  firstPermission.resolve(oldStream);
  assert.equal(await firstStart, false);
  assertEveryTrackStopped(oldStream);
  const currentStream = new FakeStream();
  secondPermission.resolve(currentStream);
  assert.equal(await secondStart, true);
  assert.equal(subject.recorders.length, 1);
  assert.equal(subject.recorders[0].stream, currentStream);
});

test("recorder requests bounded periodic chunks for in-progress byte enforcement", async () => {
  const subject = harness();
  assert.equal(await subject.capture.start(), true);
  assert.deepEqual(subject.recorders[0].startTimeslices, [
    core.MEDIA_TIMESLICE_MS,
  ]);
  assert.equal(core.MEDIA_TIMESLICE_MS, 1000);
  subject.capture.discard();
});

test("permission rejection fails closed without a recorder, file, or timer", async () => {
  const subject = harness({
    getUserMedia: async () => {
      throw new Error("denied");
    },
  });
  assert.equal(await subject.capture.start(), false);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.recorders.length, 0);
  assert.equal(subject.attached.length, 0);
  assert.equal(subject.timers.pending.size, 0);
});

test("recorder that never enters recording state fails closed", async () => {
  let returnedRecorder;
  const subject = harness({
    createRecorder: (stream) => {
      returnedRecorder = new FakeRecorder(stream);
      returnedRecorder.start = () => {
        returnedRecorder.startCount += 1;
        returnedRecorder.state = "inactive";
      };
      return returnedRecorder;
    },
  });
  assert.equal(await subject.capture.start(), false);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assertEveryTrackStopped(returnedRecorder.stream);
  assert.equal(subject.timers.pending.size, 0);
});

test("duration timer creation failure stops every track and fails closed", async () => {
  const stream = new FakeStream();
  const recorders = [];
  const capture = core.createRoutineCapture({
    getUserMedia: async () => stream,
    createRecorder: (candidateStream) => {
      const recorder = new FakeRecorder(candidateStream);
      recorders.push(recorder);
      return recorder;
    },
    createBlob: () => ({size: 1}),
    createFile: () => ({size: 1}),
    transferFile: () => [{}],
    attachFiles() {},
    clearFile() {},
    timers: {
      clearTimeout() {},
      setTimeout() {
        throw new Error("timer unavailable");
      },
    },
  });
  assert.equal(await capture.start(), false);
  assert.equal(capture.getSnapshot().state, core.STATES.FAILED);
  assertEveryTrackStopped(stream);
  assert.equal(recorders[0].state, "inactive");
});

test("stop during permission initialization cancels the operation generation", async () => {
  const permission = deferred();
  const subject = harness({getUserMedia: () => permission.promise});
  const start = subject.capture.start();
  assert.equal(subject.capture.stop(), true);
  const stream = new FakeStream();
  permission.resolve(stream);
  await start;
  assertEveryTrackStopped(stream);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.DISCARDED);
});

test("recorder error discards chunks, file input, tracks, and timer", async () => {
  const subject = harness();
  await subject.capture.start();
  const recorder = subject.recorders[0];
  const stream = recorder.stream;
  recorder.data(128);
  recorder.emit("error");
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assertEveryTrackStopped(stream);
  assert.equal(subject.attached.length, 0);
  assert.equal(subject.timers.pending.size, 0);
});

test("inactive streams and ended tracks fail closed while recording", async () => {
  for (const event of ["inactive", "ended"]) {
    const subject = harness();
    await subject.capture.start();
    const stream = subject.recorders[0].stream;
    if (event === "inactive") stream.emit("inactive");
    else stream.getTracks()[0].emit("ended");
    assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
    assertEveryTrackStopped(stream);
  }
});

test("zero chunks produce no stale file after normal Stop", async () => {
  const subject = harness();
  await subject.capture.start();
  const stream = subject.recorders[0].stream;
  subject.capture.stop();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.attached.length, 0);
  assertEveryTrackStopped(stream);
  assert.equal(subject.timers.pending.size, 0);
});

test("normal Stop creates one internal file and releases every track and timer", async () => {
  const subject = harness();
  await subject.capture.start();
  const recorder = subject.recorders[0];
  recorder.data(1024);
  subject.capture.stop();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.READY_FOR_REVIEW);
  assert.equal(subject.attached.length, 1);
  assert.equal(subject.attached[0][0].name, "routine-capture.webm");
  assertEveryTrackStopped(recorder.stream);
  assert.equal(subject.timers.pending.size, 0);
});

test("late recorder and stream events cannot invalidate a finalized capture", async () => {
  const subject = harness();
  await subject.capture.start();
  const recorder = subject.recorders[0];
  const stream = recorder.stream;
  recorder.data(1024);
  subject.capture.stop();
  const ready = subject.capture.getSnapshot();

  recorder.emit("dataavailable", {data: {size: 512}});
  recorder.emit("stop");
  recorder.emit("error");
  stream.emit("inactive");
  for (const track of stream.getTracks()) track.emit("ended");

  assert.deepEqual(subject.capture.getSnapshot(), ready);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.READY_FOR_REVIEW);
  assert.equal(subject.capture.getSnapshot().hasAttachedFile, true);
  assert.equal(subject.attached.length, 1);
  assert.equal(subject.timers.pending.size, 0);
});

test("final dataavailable emitted during STOPPING is retained before finalization", async () => {
  const recorders = [];
  const subject = harness({
    createRecorder: (stream) => {
      const recorder = new FakeRecorder(stream);
      recorder.stop = () => {
        recorder.stopCount += 1;
        recorder.state = "inactive";
        recorder.emit("dataavailable", {data: {size: 512}});
        recorder.emit("stop");
      };
      recorders.push(recorder);
      return recorder;
    },
  });
  await subject.capture.start();
  subject.capture.stop();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.READY_FOR_REVIEW);
  assert.equal(subject.attached.length, 1);
  assert.equal(subject.attached[0][0].size, 512);
  assertEveryTrackStopped(recorders[0].stream);
});

test("stop-finalization watchdog is bounded and cleared after an ordinary final event sequence", async () => {
  assert.ok(core.STOP_FINALIZATION_WATCHDOG_MS > 0);
  assert.ok(core.STOP_FINALIZATION_WATCHDOG_MS <= 10_000);
  const subject = harness();
  await subject.capture.start();
  const recorder = subject.recorders[0];
  recorder.data(128);
  subject.capture.stop();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.READY_FOR_REVIEW);
  assert.deepEqual(subject.timers.delays, [
    core.MAX_DURATION_MS,
    core.STOP_FINALIZATION_WATCHDOG_MS,
  ]);
  assert.equal(subject.timers.pending.size, 0);
  assertEveryTrackStopped(recorder.stream);
});

test("inactive recorder without a stop event fails through the watchdog and releases all resources", async () => {
  let recorder;
  const subject = harness({
    createRecorder: (stream) => {
      recorder = new FakeRecorder(stream);
      recorder.stop = () => {
        recorder.stopCount += 1;
        recorder.state = "inactive";
      };
      return recorder;
    },
  });
  await subject.capture.start();
  recorder.data(128);
  assert.equal(subject.capture.stop(), true);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.STOPPING);
  subject.timers.runDelay(core.STOP_FINALIZATION_WATCHDOG_MS);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.match(subject.capture.getSnapshot().message, /within 5 seconds/u);
  assert.equal(subject.capture.getSnapshot().hasAttachedFile, false);
  assert.equal(subject.attached.length, 0);
  assert.equal(subject.timers.pending.size, 0);
  assertEveryTrackStopped(recorder.stream);
});

test("recorder with no final data or stop event cannot remain in STOPPING", async () => {
  let recorder;
  const subject = harness({
    createRecorder: (stream) => {
      recorder = new FakeRecorder(stream);
      recorder.stop = () => {
        recorder.stopCount += 1;
      };
      return recorder;
    },
  });
  await subject.capture.start();
  recorder.data(128);
  subject.capture.stop();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.STOPPING);
  subject.timers.runDelay(core.STOP_FINALIZATION_WATCHDOG_MS);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assertEveryTrackStopped(recorder.stream);
  assert.equal(subject.timers.pending.size, 0);
});

test("late data, stop, error, stream, and track events after watchdog expiry are ignored", async () => {
  let recorder;
  const subject = harness({
    createRecorder: (stream) => {
      recorder = new FakeRecorder(stream);
      recorder.stop = () => {
        recorder.stopCount += 1;
        recorder.state = "inactive";
      };
      return recorder;
    },
  });
  await subject.capture.start();
  recorder.data(64);
  subject.capture.stop();
  subject.timers.runDelay(core.STOP_FINALIZATION_WATCHDOG_MS);
  const failedMessage = subject.capture.getSnapshot().message;
  recorder.emit("dataavailable", {data: {size: 512}});
  recorder.emit("stop");
  recorder.emit("error");
  recorder.stream.emit("inactive");
  recorder.stream.getTracks()[0].emit("ended");
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.capture.getSnapshot().message, failedMessage);
  assert.equal(subject.attached.length, 0);
  assert.equal(subject.capture.getSnapshot().hasAttachedFile, false);
  assert.equal(subject.timers.pending.size, 0);
});

test("watchdog timer creation failure fails closed immediately", async () => {
  const timers = new FakeTimers();
  const originalSetTimeout = timers.setTimeout.bind(timers);
  timers.setTimeout = (callback, delay) => {
    if (delay === core.STOP_FINALIZATION_WATCHDOG_MS) {
      throw new Error("watchdog unavailable");
    }
    return originalSetTimeout(callback, delay);
  };
  const subject = harness({timers});
  await subject.capture.start();
  const recorder = subject.recorders[0];
  recorder.data(128);
  assert.equal(subject.capture.stop(), false);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.match(subject.capture.getSnapshot().message, /bounded recording finalization/u);
  assert.equal(subject.attached.length, 0);
  assert.equal(subject.timers.pending.size, 0);
  assertEveryTrackStopped(recorder.stream);
});

test("watchdog clear failure is explicit and a late callback cannot revive capture", async () => {
  const timers = new FakeTimers();
  const ordinaryClear = timers.clearTimeout.bind(timers);
  timers.clearTimeout = (identifier) => {
    const pending = timers.pending.get(identifier);
    if (pending?.delay === core.STOP_FINALIZATION_WATCHDOG_MS) {
      throw new Error("watchdog clear failed");
    }
    ordinaryClear(identifier);
  };
  const subject = harness({timers});
  await subject.capture.start();
  const recorder = subject.recorders[0];
  recorder.data(128);
  assert.equal(subject.capture.stop(), false);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.capture.getSnapshot().hasAttachedFile, false);
  assertEveryTrackStopped(recorder.stream);
  assert.equal(subject.timers.pending.size, 1);
  subject.timers.runDelay(core.STOP_FINALIZATION_WATCHDOG_MS);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.attached.length, 0);
  assert.equal(subject.timers.pending.size, 0);
});

test("repeated Stop, Discard, and lifecycle cancellation while STOPPING are idempotent", async () => {
  for (const cancellation of ["discard", "lifecycleCancel"]) {
    let recorder;
    const subject = harness({
      createRecorder: (stream) => {
        recorder = new FakeRecorder(stream);
        recorder.stop = () => {
          recorder.stopCount += 1;
        };
        return recorder;
      },
    });
    await subject.capture.start();
    recorder.data(128);
    assert.equal(subject.capture.stop(), true);
    assert.equal(subject.capture.stop(), true);
    assert.equal(subject.timers.pending.size, 1);
    assert.equal(subject.capture[cancellation](), true);
    assert.equal(subject.capture.getSnapshot().state, core.STATES.DISCARDED);
    assert.equal(subject.capture.getSnapshot().hasAttachedFile, false);
    assert.equal(subject.timers.pending.size, 0);
    assertEveryTrackStopped(recorder.stream);
    recorder.emit("dataavailable", {data: {size: 1024}});
    recorder.emit("stop");
    assert.equal(subject.attached.length, 0);
    assert.equal(subject.capture.getSnapshot().state, core.STATES.DISCARDED);
  }
});

test("repeated Stop is idempotent and cannot attach a second file", async () => {
  const subject = harness();
  await subject.capture.start();
  subject.recorders[0].data(256);
  assert.equal(subject.capture.stop(), true);
  assert.equal(subject.capture.stop(), false);
  assert.equal(subject.attached.length, 1);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.READY_FOR_REVIEW);
});

test("explicit discard and repeated cleanup are idempotent", async () => {
  const subject = harness();
  await subject.capture.start();
  const stream = subject.recorders[0].stream;
  assert.equal(subject.capture.discard(), true);
  assert.equal(subject.capture.discard(), true);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.DISCARDED);
  assertEveryTrackStopped(stream);
  assert.equal(subject.timers.pending.size, 0);
  assert.equal(subject.attached.length, 0);
});

test("file-input cleanup failure is explicit and does not leave a false discarded state", async () => {
  const subject = harness({
    clearFile: () => {
      throw new Error("cannot clear");
    },
  });
  assert.equal(await subject.capture.start(), false);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.capture.getSnapshot().hasAttachedFile, true);
  assert.equal(subject.capture.confirmSubmission(), false);
  assert.equal(subject.capture.confirmSubmission(true), false);
  assert.equal(subject.capture.getSnapshot().confirmed, false);
});

test("track cleanup failure cannot leave a prepared capture in READY state", async () => {
  const stream = new FakeStream();
  stream.getTracks()[0].stop = () => {
    throw new Error("track stop failed");
  };
  const subject = harness({getUserMedia: async () => stream});
  await subject.capture.start();
  subject.recorders[0].data(128);
  subject.capture.stop();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.capture.getSnapshot().hasAttachedFile, false);
  assert.ok(subject.clearCount >= 2);
  assert.equal(subject.timers.pending.size, 0);
});

test("automatic 120-second limit enters the ordinary bounded Stop path", async () => {
  const subject = harness();
  await subject.capture.start();
  subject.recorders[0].data(100);
  assert.deepEqual(subject.timers.delays, [core.MAX_DURATION_MS]);
  subject.timers.runNext();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.READY_FOR_REVIEW);
});

for (const [label, size, expectedState] of [
  ["one byte below the limit", core.MAX_MEDIA_BYTES - 1, core.STATES.READY_FOR_REVIEW],
  ["exactly the limit", core.MAX_MEDIA_BYTES, core.STATES.READY_FOR_REVIEW],
  ["one byte above the limit", core.MAX_MEDIA_BYTES + 1, core.STATES.FAILED],
]) {
  test(`cumulative capture handles ${label}`, async () => {
    const subject = harness();
    await subject.capture.start();
    const recorder = subject.recorders[0];
    const stream = recorder.stream;
    recorder.data(size);
    if (size <= core.MAX_MEDIA_BYTES) subject.capture.stop();
    assert.equal(subject.capture.getSnapshot().state, expectedState);
    assertEveryTrackStopped(stream);
    assert.equal(subject.timers.pending.size, 0);
    assert.equal(
      subject.capture.getSnapshot().hasAttachedFile,
      size <= core.MAX_MEDIA_BYTES,
    );
  });
}

test("cumulative chunks are rejected immediately on the byte that crosses 15 MiB", async () => {
  const subject = harness();
  await subject.capture.start();
  const recorder = subject.recorders[0];
  recorder.data(core.MAX_MEDIA_BYTES - 10);
  recorder.data(11);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
  assert.equal(subject.attached.length, 0);
  assertEveryTrackStopped(recorder.stream);
});

for (const failure of ["Blob", "File", "DataTransfer", "attach"]) {
  test(`${failure} failure leaves no READY state or stale file`, async () => {
    const throwing = () => {
      throw new Error(`${failure} failed`);
    };
    const subject = harness({
      ...(failure === "Blob" ? {createBlob: throwing} : {}),
      ...(failure === "File" ? {createFile: throwing} : {}),
      ...(failure === "DataTransfer" ? {transferFile: throwing} : {}),
      ...(failure === "attach" ? {attachFiles: throwing} : {}),
    });
    await subject.capture.start();
    const recorder = subject.recorders[0];
    recorder.data(512);
    subject.capture.stop();
    assert.equal(subject.capture.getSnapshot().state, core.STATES.FAILED);
    assert.equal(subject.capture.getSnapshot().hasAttachedFile, false);
    assertEveryTrackStopped(recorder.stream);
    assert.equal(subject.timers.pending.size, 0);
  });
}

test("confirmed submission survives lifecycle events; unconfirmed capture does not", async () => {
  const subject = harness();
  await subject.capture.start();
  subject.recorders[0].data(64);
  subject.capture.stop();
  assert.equal(subject.capture.confirmSubmission(), true);
  assert.equal(subject.capture.lifecycleCancel(), false);
  assert.equal(subject.capture.getSnapshot().state, core.STATES.READY_FOR_REVIEW);

  const unconfirmed = harness();
  await unconfirmed.capture.start();
  unconfirmed.recorders[0].data(64);
  unconfirmed.capture.stop();
  assert.equal(unconfirmed.capture.lifecycleCancel(), true);
  assert.equal(unconfirmed.capture.getSnapshot().state, core.STATES.DISCARDED);
  assert.equal(unconfirmed.capture.getSnapshot().hasAttachedFile, false);
});

test("submission confirmation cannot bypass an active recording", async () => {
  const subject = harness();
  await subject.capture.start();
  assert.equal(subject.capture.confirmSubmission(true), false);
  assert.equal(subject.capture.getSnapshot().confirmed, false);
  subject.capture.lifecycleCancel();
  assert.equal(subject.capture.getSnapshot().state, core.STATES.DISCARDED);
});

test("page visibility, pagehide, beforeunload, and submission wire to the core", () => {
  class Element extends FakeEventTarget {
    constructor() {
      super();
      this.disabled = false;
      this.value = "";
      this.files = [];
      this.textContent = "";
      this.classList = {toggle() {}};
    }
  }
  const start = new Element();
  const stop = new Element();
  const discard = new Element();
  const status = new Element();
  const fileInput = new Element();
  const form = new Element();
  const workspace = new Element();
  workspace.dataset = {captureMode: "AUDIO_RECORDING"};
  form.querySelector = () => fileInput;
  const document = new FakeEventTarget();
  document.hidden = false;
  document.querySelector = (selector) =>
    ({
      "#record-start": start,
      "#record-stop": stop,
      "#record-discard": discard,
      "#recording-status": status,
      "#capture-form": form,
      "#capture-workspace": workspace,
    })[selector] || null;
  const window = new FakeEventTarget();
  const calls = {
    confirm: 0,
    lifecycle: 0,
    start: 0,
    stop: 0,
    discard: 0,
    mediaConstraints: null,
  };
  window.Care4RoutineCaptureCore = {
    STATES: core.STATES,
    createRoutineCapture(options) {
      calls.mediaConstraints = options.mediaConstraints;
      return {
        confirmSubmission() {
          calls.confirm += 1;
          return true;
        },
        discard() {
          calls.discard += 1;
        },
        lifecycleCancel() {
          calls.lifecycle += 1;
        },
        start() {
          calls.start += 1;
          return Promise.resolve(true);
        },
        stop() {
          calls.stop += 1;
        },
      };
    },
  };
  window.MediaRecorder = function MediaRecorder() {};
  window.DataTransfer = function DataTransfer() {};
  window.Blob = function Blob() {};
  window.File = function File() {};
  const navigator = {
    mediaDevices: {getUserMedia() {}},
  };
  const source = fs.readFileSync(
    path.join(__dirname, "../../static/js/routine-capture.js"),
    "utf8",
  );
  vm.runInNewContext(source, {
    Boolean,
    document,
    navigator,
    window,
  });
  start.emit("click");
  stop.emit("click");
  discard.emit("click");
  fileInput.files = [{}];
  form.emit("submit", {preventDefault() {}});
  document.hidden = true;
  document.emit("visibilitychange");
  window.emit("pagehide");
  window.emit("beforeunload");
  assert.equal(calls.mediaConstraints.audio, true);
  assert.equal(calls.mediaConstraints.video, false);
  delete calls.mediaConstraints;
  assert.deepEqual(calls, {
    confirm: 1,
    lifecycle: 3,
    start: 1,
    stop: 1,
    discard: 1,
  });
});
