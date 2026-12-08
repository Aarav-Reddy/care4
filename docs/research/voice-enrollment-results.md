# Longer voice enrollment

## How to use it

Sign in to local Care4. Open **My voice**, choose synthesis, and select the four extra readings before granting permission.
Each of the six recordings starts with a separate button press. Each lasts up to six seconds. The page shows how many readings contributed.
The extended fit requires both original prompts and at least one recognized extra prompt. Type a new English sentence to hear the result.
The session uses memory on the speaker's device. The five-minute expiry, withdrawal button and text-only practice also apply here.
[Operating guide](../operations/self-voice-lab.md)

## What extra recordings change

The converter combines reference vectors from accepted speech and uses the result to set 6,144 biases in its reverse flow.
The sentence generator uses accepted speech to estimate pitch and rate.
Care4 checks whether differences in frequency response recur across different texts.
Each reading serves once as the test for a correction predicted from the other readings.
A class of speech frames needs an improvement on at least three quarters of the available comparisons.
The first two prompts continue to supply pronunciation feedback and the accent classifier input.

## New sentences and speaker likeness

### Browser recording format

We passed each synthetic enrollment clip through the production microphone processor at a simulated native rate of 48 kHz.
The model received the same 16 kHz mono format that Chrome sends. Only synthesis permission was enabled.
The original reference recordings kept their full bandwidth. The test used three synthetic voices and four unseen sentences for each voice.
Five of six readings passed for each extended fit. Both modes produced all 12 requested recordings.

| Measure | Two readings | Six readings |
|---|---:|---:|
| Mean spectral-envelope error | 1.73 dB | 1.68 dB |
| Mean median-pitch error | 1.14 semitones | 0.93 semitones |
| Mean pitch-movement error | 2.39 semitones | 2.40 semitones |
| Mean duration error | 183 ms | 170 ms |
| Recognizer word errors | 8/78 | 8/78 |
| Voice ranked first of three, matching sentence | 12/12 | 12/12 |
| Voice ranked first of three, different sentences | 9/12 | 8/12 |

The stock voice ranked first on four of 12 different-sentence comparisons. The independent evaluator matched the original speaker in all 36 reference controls.
Using six readings improved average pitch and timing. Different-sentence speaker recognition remained weaker than the standard fit on this panel.
[Browser-format results](voice-enrollment-browser-evaluation.json)

### Original generator recordings

The model test enrolled three fictional voices from their original 24 kHz waveforms. Each said four sentences that were absent from enrollment.
Care4 accepted five of the six offered readings for each voice. Both modes completed every sentence.
SpeechBrain's frozen VoxCeleb encoder measured voice similarity independently of OpenVoice, KittenTTS and the accent model.
It matched all 36 original cross-text reference comparisons. Cosine similarity is a model score. It does not give a probability of human recognition.

| Mean across 12 comparisons unless stated | Two readings | Six readings |
|---|---:|---:|
| Voice cosine, same test sentence, higher is closer | 0.494 | 0.516 |
| Correct voice ranked first of three, same sentence | 12/12 | 12/12 |
| Correct voice ranked first of three, different sentences | 9/12 | 8/12 |
| Voice cosine, different sentences, higher is closer | 0.418 | 0.434 |
| Spectral-envelope error | 1.65 dB | 1.47 dB |
| Median pitch error | 1.09 semitones | 0.74 semitones |
| Pitch movement error | 2.08 semitones | 2.23 semitones |
| Duration error | 184 ms | 167 ms |
| Recognizer word errors across 78 scripted words | 8 | 11 |

For the different-sentence test, each clone competed against three reference voices. All reference recordings used different wording from that clone.
Both Kitten voices ranked first on all four sentences in both modes. Kokoro Isabella fell from one first-place match to zero.
The mean cosine margin over the nearest alternative moved from 0.1783 to 0.1800.
The recognizer made two errors on the original 78 words. Its error counts can reflect the recognizer, synthesis, or both.
Four texts and three synthetic voices cannot establish a population effect or complete imitation of a person.
[Case results and denominators](voice-enrollment-evaluation.json) · [Independent evaluation model](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb)

### Isolating how Care4 combines references

A separate experiment held the sentence generator's waveform fixed. It produced 45 conversions from three synthetic voices and three new sentences.
Across nine clean comparisons, increasing the references reduced spectral error from 1.969 to 1.471 dB.
The extended converter reduces the influence of an isolated reference vector. On clean samples, its outputs matched simple averaging in all nine cases.
Replacing one reading with another synthetic voice increased the difficulty. Weighting reduced mean spectral error from 1.498 to 1.472 dB.
It helped the Kokoro voice and increased the mean error for both Kitten voices. The correct voice ranked first in five of nine cases with either method.
[Reference-pooling results](voice-reference-pooling.json)

### An alternative converter setting

We tested a correction for the effect of word choice on the reference encoder.
It estimated how reference vectors changed when the target and the generator said the same enrollment text.
The test used three synthetic voices and four new sentences. Both conditions received identical generated input for each sentence.
We set the acceptance criteria before scoring. Correct cross-text matches rose from 7/12 to 8/12.
The mean margin over the closest competing voice increased from 0.06166 to 0.08185. Spectral error fell from 1.428 to 1.236 dB.
Pitch error rose from 0.928 to 1.073 semitones. Word errors rose from three to four across 78 words.
The extra recognizer error occurred on “Do not turn the light off.” The recognizer retained “not” in both versions.
The extra word error failed the acceptance criterion. The candidate remains a benchmark experiment. Care4 uses the reference-pooling method described above.
[Fixed protocol](voice-matched-condition-protocol.json) · [All cases](voice-matched-condition-evaluation.json)

### Controlled frequency-response test

This experiment used actual synthesized speech from one public voice. It applied a known low-pass filter to imitate a change in recording conditions.
The source waveform stayed fixed across methods. Three sentences were held out. The independent measure was the average spectral-envelope error in dB.

| Recording condition | Two readings | Six readings |
|---|---:|---:|
| All readings clean | 0.00 | 0.00 |
| All readings had the same filter | 5.30 | 5.26 |
| Only the first enrollment reading lacked the filter | 5.54 | 5.25 |

The longer fit reduced the error on each colored test sentence. This experiment isolates the filter. It does not measure recognition of a person.
Run `node scripts/benchmark_voice_shared_response.mjs` to print the individual results.

## Reproduce the speaker comparison

The optional evaluator uses the existing local speech environment. It accepts fixed, generated speech through the benchmark.
To provision the evaluator on an approved network, run `.venv/bin/python -B scripts/prepare_benchmark_speaker.py`.
The installed evaluator can run offline. Use `node scripts/benchmark_voice_enrollment.mjs --speaker-metric --listening-example`.
Add `--browser-input` to reproduce the microphone-format comparison and its listening sample.
The listening file plays the synthetic reference, two-reading clone and six-reading clone saying “Leave the green coat on the chair.”
To repeat the fixed-source test, run `node scripts/benchmark_voice_reference_pooling.mjs`.
Normal app usage requires no evaluation checkpoint. [Model provenance and license](../release/dependency-and-license-ledger.md)
