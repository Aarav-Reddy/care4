# My voice in Care4

Start the configured local app with `.venv/bin/python scripts/care4.py run`. Sign in and open **My voice** in the navigation, or open `/my-voice/`.
This page requires a threaded, single-process local server on macOS or Linux. Each browser tab needs its own enrollment.
Choose analysis, synthesis, or both. Synthesis also offers a longer enrollment with four extra prompts.
Use the microphone button for each prompt. Two readings allow up to 12 seconds of audio. Six readings allow up to 36 seconds.
Use your normal speaking voice. Keep the same microphone position for each reading.
Care4 uses the first two prompts to check individual sounds and compare them with 16 English accent reference groups.
A reference name describes the training recordings. It does not establish where a speaker comes from.
Care4 can withhold either result.
To hear the clone, enter a new English sentence of up to 20 words and 120 characters. Select **Play synthetic voice**.
To hear both enrollment lengths, select **Compare two and six readings** before recording.
After the six prompts, enter one sentence and select **Generate versions of this sentence**.
Select **Play two-reading voice** or **Play six-reading voice** to hear the same words. You can replay either version.
The page identifies each available version. Editing the sentence clears both clips. Care4 collects no listening ratings.
Names and unfamiliar words can sound different from the spelling you intended. Check the wording as well as the sound.
Select **Withdraw and clear session** to stop playback and remove the worker and its temporary parameters.
Hiding the page ends practice. Sessions expire after five minutes. The disconnect watchdog runs once per second on a 24-second lease.

The local API accepts `v5:adult-self:compare-synthesis` or `v5:adult-self:compare-both` for paired listening.
Both use six separate reading requests. The second grant also allows accent feedback.
The final reading response includes `comparison.two` and `comparison.six`, which indicate the available fits.
One `POST /my-voice/api/compare/` request supplies the text for both versions. Each fit uses its own enrolled parameters.
The response starts with two unsigned 32-bit big-endian byte lengths, for the two-reading and six-reading clips in that order.
The clips follow as 24 kHz mono, little-endian float32 PCM. A zero length indicates an unavailable fit.
The server rejects paired playback with older grants. Ordinary v3 and v4 playback continues to use `/my-voice/api/play/`.

Operators can enable a local listening trial with `CARE4_VOICE_MODEL_TRIAL=1 .venv/bin/python scripts/care4.py run`.
The trial checkbox appears only when the local operator enables it. It starts unchecked.
Select **Try the experimental six-reading voice** to compare it with the standard two-reading voice.
Its speaker comparison score can get worse. The experimental version checks generated words and can try one slower rendition.
The trial uses the same six recordings, session limit and withdrawal control.
Its consent tokens are `v6:adult-self:trial-compare-synthesis` and `v6:adult-self:trial-compare-both`.
The former requests playback. The latter also requests accent feedback. Trial responses set `comparison.experimentalSix` to `true`.

### Local model installation

The local machine used the installed KittenTTS, Wav2Vec2 and ONNX Runtime assets. [Base voice setup](local-voice.md)
The neural converter uses the OpenVoice V2 weights and a separate Python environment. The tested host used CPython 3.13 on Apple silicon.
Run the following only during model installation on an approved network. Normal voice practice uses no hosted model.

```sh
python3 -m venv .care4/voice-models/reference-runtime
.care4/voice-models/reference-runtime/bin/python -m pip --isolated install --no-cache-dir --only-binary=:all: --index-url https://pypi.org/simple torch==2.8.0 torchaudio==2.8.0 numpy==2.2.6 scipy==1.15.3 speechbrain==1.0.3
python3 scripts/prepare_openvoice.py
python3 scripts/prepare_commonaccent.py
```

The installer verifies the exact publisher files. The converter rechecks the model and inference code when it starts.
The app can use an existing installation. It never runs the installer. [OpenVoice model card](https://huggingface.co/myshell-ai/OpenVoiceV2)

### Technical changes

The trained speaker encoder produces a 256-value vector for each accepted recording.
Care4 combines the recordings and folds the resulting vector into 6,144 bias values in the converter's reverse flow.
The longer enrollment also checks whether a frequency correction learned from other prompts improves the fit on a withheld prompt.
For each frequency band it uses the median correction. It applies a filter only when enough prompts show a gain.
The private worker also adapts Kitten's pitch projection and speaking rate. It synthesizes the new sentence, then converts that speech to the enrolled tone.
The original publisher weights stay available. The speaker-specific changes exist only in process memory.
The whole-reading comparison uses the authors' CommonAccent English ECAPA classifier. The pronunciation renderer uses the individual sound measurements.
It preserves uncertain sounds at the base pronunciation. A broad reference label never sets the pronunciation of every word.

The benchmark uses held-out sentences and a deliberately swapped reference voice. It measures pitch, pitch movement, spectral differences, duration and word preservation.
The six-reading benchmark also compares voices on different sentences with an independent model. [Results and listening example](../research/voice-enrollment-results.md)

```sh
node scripts/benchmark_voice_cloning.mjs
node scripts/benchmark_voice_accent.mjs
node scripts/benchmark_voice_response.mjs
```

## Earlier standalone experiment

The Care4 voice lab is a local research prototype for an adult using their own voice.
It can compare two pronunciations of a prompted English word and generate three fixed practice lines.
The model uses your sample to approximate how you sound. Human voice fidelity remains unverified.

### Start the standalone experiment

1. From the Care4 directory, run `python3 scripts/care4.py voice-lab` in a private terminal.
2. Open the local address on the same device. Type the browser's six-digit pairing code in that terminal within 60 seconds.
3. Read the notice. Select the uses you want and confirm your choices.
4. Start the microphone, read the short phrase aloud, and stop. Keep other speakers out of the recording.
5. Read the pronunciation result if you selected analysis. The lab can decline an uncertain comparison.
6. Select a labelled synthetic phrase if you selected synthesis and the lab accepted the take.
7. Select **Withdraw and clear session** to erase the session and stop playback. Restart the command for another session.

The text exercise works without a microphone. Press Ctrl+C in the terminal to stop the local process.
The local tests used Node.js 24.14.0 and the pinned KittenTTS, Wav2Vec2 and ONNX Runtime assets.
A browser must support microphone access and Web Audio on loopback. A missing asset or declined microphone blocks voice processing.

## What the models change

Wav2Vec2 checks the complete phrase and locates the target word. An acoustic comparison measures how closely that word matches the model's pronunciation examples.
These results concern a specific sound in a specific prompt. They cannot establish a speaker's nationality or general accent.
The synthesizer fits a mixture of public voice conditioning vectors and a speaking rate.
It tries up to two intermediate mixtures and checks their measured error against the nearest tested mixture.
It can also select a modified KittenTTS checkpoint. That version changes all 64 weights and the bias of the pitch projection.
Care4 verifies the publisher file before modifying an in-memory copy. The original checkpoint stays available for comparison.
A requested pitch shift may differ from the pitch change heard in the final audio.
The benchmark gives the model's two random sound sources different seeds for calibration and testing.
Within each role, fresh sessions reproduced the first waveform on the tested runtime. Later waveforms depend on call order.

## Consent and cleanup

Pronunciation analysis and synthesis have separate permissions. Each starts off.
The speaker grants permission for this session and retains control of their voice.
An organization account grants no voice rights. The lab supplies no function for training a shared model or releasing a speaker's recordings.
Voice processing happens in browser and local process memory. The host uses no cloud endpoint.
After consent, closing or hiding the page ends the session. The server also enforces an 18-second disconnect deadline and a five-minute session limit.
A withdrawal stops the model worker and prevents further synthesis. Operating system snapshots and recordings made outside Care4 are outside this protection.

## Reproduce the evaluation

Run these commands from the repository root with the installed public model files.
They generate fictional speech in memory. They require no microphone, personal data or network connection.

```sh
node scripts/benchmark_voice_lab.mjs --compare-anchors
node scripts/benchmark_voice_transfer.mjs
```

The first test compares stock and fitted KittenTTS on new phrases. The second enrolls the stock Kokoro Isabella voice from a different synthesizer.
Results from synthetic speech do not establish person-level accuracy or a commercial advantage. [Results and limits](../research/voice-lab-results.md)
