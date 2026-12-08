# Care4 voice adaptation experiments

These experiments use public models and synthetic speech. No person enrolled.

The newer in-app experiment uses a trained speaker encoder and new user-entered text. [In-app results](in-app-voice-results.md)

## Final test on the fitted model family

The test used two new mixtures of the public Kitten voices. It varied the enrollment word, pronunciation and pitch across 12 conditions.
Eleven enrollments produced usable profiles. Each profile generated two new sentences, giving 22 of 24 planned comparisons.

| Mean error on the same 22 sentences | Stock voice | Best of three mixtures with rate and pitch fitting | Fitted intermediate mixture with rate and pitch fitting |
|---|---:|---:|---:|
| Spectral envelope, dB | 1.405 | 0.603 | 0.534 |
| Median pitch, semitones | 2.479 | 1.418 | 1.311 |
| Duration, ms | 778 | 152 | 157 |

The intermediate mixture had lower spectral error than the stock voice in 18 of 22 comparisons.
It also had lower spectral error than the three-mixture method in 13 of 22 comparisons. Its average duration error increased slightly against that method.
The pitch intervention moved in the intended direction on six of six adjustments. The measured change ranged from 1.32 to 2.82 semitones in magnitude.

The recognizer recorded six word errors per 110 words for the fitted voices and six for the reference.
It recorded zero for the stock voice on the same text. The experiment used the same recognizer family for enrollment and transcription.

The pronunciation comparison returned seven correct labels, four abstentions and one wrong label in 12 conditions.
The error concerned an omitted final R in “more.” All four results for “after” matched the requested pronunciations.
It withheld all eight additional readings with silence, noise, the wrong phrase, or speech mixed with equal-power noise.

[Case-level results and source fingerprints](voice-lab-benchmark.json) · [Verification record](voice-lab-verification.md)

## Final test on a different model

Care4 withheld all four pronunciation labels for Kokoro's Isabella voice after the repeatability correction.
Three of the four enrollments produced speech. The recognizer rejected the fourth enrollment before fitting.
The test used one reference speaker and one new sentence, “Please wait a moment.”

| Enrollment pronunciation | Spectral error, dB | Pitch error, semitones | Duration error, ms |
|---|---:|---:|---:|
| Stock Kitten output | 2.56 | 1.79 | 267 |
| Final R in “more” | 2.20 | 0.92 | 192 |
| Final R omitted in “more” | No output | No output | No output |
| Stock vowel in “after” | 2.69 | 4.51 | 467 |
| Broad vowel in “after” | 2.31 | 0.42 | 217 |

Lower errors mean a closer acoustic match. Two fitted outputs improved all three measurements. One worsened all three.
The same unfamiliar voice gave different results depending on the enrollment reading.

## First experiment

KittenTTS generated ten enrollment takes using voice mixtures outside the three fitting choices.
On isolated words, the pronunciation comparison identified the stock pronunciations in 4/4 cases.
It abstained on all six altered pronunciations. The recognizer frequently rejected the target word.
Only four enrollments produced profiles. This supplied eight of the twenty planned held-out comparisons.
The pitch intervention itself moved in the requested direction for all six adjustments across three new phrases.
The team then changed enrollment to short carrier phrases and compared the target word within each phrase.

In the first test with Kokoro Isabella, Care4 returned no pronunciation label on any of four isolated-word probes.
One probe produced a fitted voice. Its pitch and spectral errors improved on one new sentence, while its duration error increased.
This result motivated retaining both abstentions and failed enrollments in all denominators.

## Transfer before the repeatability correction

The source was Kokoro Isabella. Its checkpoint and preset never contributed to Kitten's fitting bank.
Kokoro generated four enrollment phrases and one new reference sentence, “Please wait a moment.”
Each take used a single gain to set its peak to 90% of digital full scale before enrollment.

| Generated pronunciation | Analysis result | Spectral error, dB | Pitch error, semitones | Duration error, ms |
|---|---|---:|---:|---:|
| Stock Kitten comparison with the new sentence | Baseline | 2.59 | 2.79 | 267 |
| Final R in “more” | Correct match | 2.09 | 1.17 | 192 |
| Final R omitted in “more” | Recognizer rejected the phrase | — | — | — |
| Stock vowel in “after” | Uncertain, synthesis available | 2.71 | 4.84 | 442 |
| Broad vowel in “after” | Uncertain, synthesis available | 2.34 | 0.54 | 217 |

One of four probes received a pronunciation label. It was correct. Three probes produced an imitation.
Two of those three reduced all three acoustic errors. One increased all three errors.
The first recognition step can reject the pronunciation that the lab intends to examine.

## Repeatability correction

Two independent integration runs labelled a plain final R as omitted.
The early method could choose a pronunciation from a different model voice simply because it sounded closer.
The revised comparison first matches the surrounding speech. It then compares both versions of the target word in the same reference voice.
The whole-word and vowel comparisons must agree.
These measurements cover overlapping parts of the same recording. Their agreement does not give a probability of correctness.

The publisher model also has two random source operators. Care4 now gives them explicit seeds in verified memory copies.
Calibration and evaluation use different seeds. New sessions reproduced the same first waveform byte for byte within each role on this runtime.
The two roles produced different waveforms. Call order still matters because the generator advances its state.

### Separate repeat test

A focused synthetic repeat test returned 12 correct labels, six abstentions and zero wrong labels across 18 challenges.
It identified the plain final R in all three repeats of the earlier failing condition.
At a different voice mixture, the same word had one correct label and two abstentions.
Repeated readings of the same synthetic voices cannot estimate accuracy across people.

## How to interpret the evidence

The same-family test generates targets between KittenTTS presets. It measures recovery within a known model family.
Kokoro uses different weights and a voice absent from the Kitten fitting bank. Its test still covers just one synthetic voice.
Pitch, spectral envelope, duration and recognized words measure different properties. None establishes that listeners recognize a person.
Kokoro uses its stock generator. Its output, and hardware-dependent timing, can vary across runs.

The benchmark scripts print case-level results, abstentions and aggregate errors. They never write audio files.
[Run both tests](../operations/self-voice-lab.md)
