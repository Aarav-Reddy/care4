# Local practice voice

## Meet Rowan in the interview

Open the C-201 ordinary-routine session. Select **Play** to hear the stock voice. Rowan is a fictional older adult.
The author chose Rowan’s pronunciation and pauses for this character. Age does not determine these choices.
The first exchange includes a soft ending on “listening.” Listen for the pronunciation of “more” during the next reply.
The screen shows the same dialogue throughout playback. The text and action buttons also work without audio.

## Select settings from an authorized sample

Use the interview runtime only for fictional records. For a consenting speaker, use a separately authorized local TRAINING runtime.
An operator must enable the switches below in that runtime’s protected configuration.

| Setting | Value |
|---|---|
| `CARE4_OPERATIONAL_MODE` | `TRAINING` |
| `CARE4_SAMPLE_VOICE_REVIEW_ENABLED` | `true` |
| `CARE4_ROUTINE_RECORDING_ENABLED` | `true` |

Start that configured runtime with `python3 scripts/care4.py run --host 127.0.0.1`. Select its existing data root through `CARE4_DATA_ROOT`.
Use one server process. The review page requires a loopback connection and a server that explicitly reports single-process WSGI.
Enable recording and synthetic speech for the speaker’s organization. The sample must already exist under valid audio recording consent.
Use an exact published care profile and communication style with effective consent for non-identifying synthetic speech characteristics.

1. The speaker opens **Care recipients**, selects their profile, and opens **Sample voice permissions** for the published style.
2. The speaker selects their recording, pronunciation, pauses, and articulation. They approve the specific settings for one hour.
3. A verified representative may perform this step within their recipient access. They must also be the accepted representative grantor for that speech consent.
4. A different authorized reviewer opens the same page. They need both recording management and synthetic speech management access for the recipient.
5. The reviewer selects **Open the authorized sample in a new tab**. They listen, close that tab, and compare it with the three choices.
6. The reviewer selects **Confirm sample review** only when the choices fit. Use **Reject unsupported choices** when the options cannot represent the speaker.
7. The assigned candidate opens the ordinary-routine session and selects **Play**. They hear the selected settings on the stock voice.

| Choice | What the model changes |
|---|---|
| Stock pronunciation | Uses the model’s standard English word pronunciations. |
| Omit selected final R sounds | Changes “before,” “familiar,” “more,” “after,” and “for.” |
| Broad AH vowel | Changes “after,” “answer,” “last,” and “task.” |
| Additional pauses | Adds 240 milliseconds after a speech segment ending in “please wait,” “a moment,” or “moment to finish.” |
| Soft endings | Reduces high-frequency energy during the final 220 milliseconds of segments ending in “friend,” “moment,” “routines,” or “listening.” |

These settings cannot represent an entire accent or reproduce an individual voice. The reviewer can decline a match.
The model receives approved text and the selected settings. It never receives the recording.
The browser checks permission before generating each styled segment, before playback, and when resuming paused audio.
The ordinary-routine template is the only eligible scenario. Candidate voice input remains exclusive to the fictional interview.
Care4 does not score pronunciation, clarity, or pauses. A human reviews substantive actions.

## Withdraw, correct, or inspect the choices

The speaker or reviewer can open **Sample voice permissions** and select **Withdraw sample permission and clear choices**.
The speaker can replace the choices. Every replacement requires fresh review. Close the sample tab after listening.
The assigned candidate's next voice check fails if the sample is deleted, expires, loses its permissions, or changes.
A segment already playing can finish. The candidate can stop it immediately or continue using text.

Care4 keeps the selected settings and pseudonymous approval links in one local process’s memory for at most one hour.
Withdrawal, rejection, or a server restart clears them earlier. The speaker can inspect the active choices on the permission page.
These temporary choices do not enter backups, exports, assessments, or model training.
The encrypted recording retains its original deletion and export controls. Use the organization's existing privacy request process for the recording.
The audit chain records the actor, style version, action, time and result. It excludes the sample content and selected characteristics.
Disabling the review setting and restarting the training server disables the feature. No database migration is required.
