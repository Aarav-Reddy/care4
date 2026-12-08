"use strict";

(() => {
  if (typeof window.BroadcastChannel !== "function") return;
  let channel;
  try {
    channel = new window.BroadcastChannel("care4-synthetic-speech-control");
    channel.postMessage("CANCEL_ACTIVE_PLAYBACK");
    channel.close();
  } catch (_error) {
    if (channel) channel.close();
  }
})();
