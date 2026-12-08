# New-sentence voice cloning and accent recognition

The first benchmark below measures standard two-reading enrollment. The signed-in app also supports [longer enrollment](voice-enrollment-results.md).

## What the app reproduced

Two synthetic speakers each supplied two enrollment readings. Neither speaker read a test sentence during enrollment.
One speaker was Kokoro Isabella, from a different synthesizer. The second used a withheld Kitten voice mixture with a pitch shift.
Each speaker had three new test sentences. The full path generated six of six recordings.

| Mean error on six comparisons | Stock Kitten | Same stock speech converted using the correct reference | Same stock speech converted using the other reference | Full Care4 workflow |
|---|---:|---:|---:|---:|
| Spectral envelope, dB | 2.50 | 1.81 | 1.96 | 1.86 |
| Median pitch, semitones | 4.16 | 0.97 | 3.24 | 0.92 |
| Pitch movement, semitones | 3.30 | 2.27 | 2.90 | 2.34 |
| Duration, ms | 656 | 660 | 660 | 246 |
| Recognizer errors / 34 expected words | 0 | 1 | 1 | 0 |

Lower errors mean closer measurements. The full workflow combined the speaker's pitch, rate, measured pronunciation, spectral adjustment and neural tone conversion.
It reduced spectral and median pitch errors on all six sentences. It reduced pitch movement and duration errors on four of six.
The fixed-source columns isolate the effect of changing the converter's reference.
The correct reference beat the swapped reference on spectral error in only three of six comparisons.
The pitch movement metric compares eight successive groups of voiced frames after subtracting each recording's median pitch.
It does not align vowels or words. On the Kitten speaker's negative sentence, pitch movement error increased from 3.61 to 4.25 semitones.
The recognizer transcribed the full output of that sentence correctly. The test includes no blinded human judgments.

The new texts were “Please bring the blue blanket,” “I cannot take the last cup,” and “Please wait by the garden door.”
Both synthetic sources can vary with model state. These six comparisons give no estimate for other speakers, microphones or languages.
[Per-sentence measurements](voice-cloning-evaluation.json) · [Within-speaker filter experiment](voice-response-ablation.json)

## What the accent system detected

CommonAccent compares the whole readings with 16 English speech reference groups.
It returned **England** for Kokoro Isabella and **United States** for the Kitten example. Each result required agreement across both readings.
It withheld the label for both mixed-speaker pairings and the silence control.
Changing selected vowels and R sounds in the Kitten reference left the group label unchanged.
These fictional voices have no human accent ground truth. This test demonstrates sensitivity to the recordings and the limits of the group label.
The authors' published accuracy applies to their test data. [Care4 classifier results](voice-accent-classifier.json) · [Authors' model card](https://huggingface.co/Jzuluaga/accent-id-commonaccent_ecapa)

The word-level method has separate ground truth. The benchmark supplied the sounds directly to the synthesizer.
Four conditions on two held-out public voice presets gave eight feature decisions. The analyzer called three correctly and withheld five.
It made no wrong calls in these eight decisions. It did not establish omitted R on either held-out non-rhotic condition.
The independent development split also produced three correct calls and five abstentions.
The renderer can apply a supported sound change to new words. It keeps the base pronunciation where the evidence is insufficient.
[Acoustic results and abstentions](voice-pronunciation-evaluation.json)

## What is specific to Care4

The app derives a 256-value voice representation from two readings. It folds that representation into 6,144 temporary parameters in the OpenVoice reverse flow.
An independent regression compared the resulting flow with the publisher's unmodified conditioning calculation. It also checked restoration of the original weights.
Care4 separately fits a continuous adjustment to the 65 values in Kitten's pitch projection.
A spectral correction requires agreement between both readings. It reduced mean spectral error from 4.24 to 4.00 dB in a deliberate recording-coloration test.
That control tests microphone-like coloration. It cannot establish human voice likeness. [Implementation and verification](in-app-voice-verification.md)

The public weights and the conditioning calculation can be reproduced elsewhere. A commercial advantage still needs a measured advantage on the buyer's task.
A consented care-speech benchmark could measure whether trainees hear the correct person, wording, negation and urgency on unfamiliar instructions.
No human trial, paid pilot or exclusivity claim follows from these tests. [Business evidence](../business/moats-and-competition.md)

## Listen or reproduce

Run `node scripts/benchmark_voice_cloning.mjs --listening-example` to generate the three-part listening file.
It plays the synthetic reference, stock voice and full Care4 clone saying the same new sentence.
This option accepts only the fixed synthetic benchmark inputs. The in-app enrollment has no file export.
[Setup and operating guide](../operations/self-voice-lab.md)
