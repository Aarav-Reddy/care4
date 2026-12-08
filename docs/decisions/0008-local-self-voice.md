# Private analysis and synthesis of a speaker's own voice

The operator approved this scope on December 1, 2026. Manifest 1.5 adds an in-app enrollment for the two local capabilities.
The earlier prohibitions continue to govern care sessions, customers' stored recordings, staff and candidate assessments.

## In-app amendment

The **My voice** page accepts an adult's own live readings and newly typed sentences. It obtains fresh, separate permissions on each enrollment.
The browser sends each reading to Care4 on the speaker's device. Django verifies the signed-in session, local connection, browser origin and tab key.
The default session takes two readings. An adult can choose four extra synthesis prompts before recording. Each take lasts up to six seconds.
An adult choosing six readings can also request a private comparison. This separate choice fits both a two-reading and a six-reading profile.
The comparison synthesizes one typed sentence with each available fit. It uses the same six recordings and records no listener rating.
The local worker releases the recordings after fitting. The session holds the derived parameters until withdrawal or expiry.
A separate research comparison adds a second server gate and an explicit speaker choice. Only the six-reading arm uses the experimental converter settings.
This choice supports listening to a private fit that passed some acoustic comparisons and failed a speaker-ranking test. [Results](../research/voice-browser-comparison.md)
Pronunciation and accent analysis still use the two original prompts.
The session worker can measure pronunciation, clone the private voice, or perform both selected uses.
Private analysis can report similarity to one of the CommonAccent model's 16 publisher-defined English reference groups.
The UI explains the model's limited set. Neither a group name nor its score establishes identity, ancestry, citizenship, or nationality.
The synthesis path uses the word-level acoustic evidence. It does not infer how the speaker says other sounds from a regional label.
For synthesis, the learned converter builds a temporary speaker representation. Care4 uses it to condition new speech and never compares it with enrolled identities.
Raw recordings, transient parameters, text and generated speech have no database or backup location. The existing account login follows its own retention policy.
Withdrawing ends the worker process group. Page exit, a lost connection and absolute expiry also end the session.
The page provides the same text-only exercise without voice enrollment. [In-app guide](../operations/self-voice-lab.md)

The following enrollment and legal review originally covered the standalone experiment. Its consent never authorizes the new page.

## Enrollment

An adult starts a private session on their own device. They attest that only their live voice will be present.
They separately choose comparison of a prompted pronunciation and synthesis of fixed practice lines.
The second permission allows Care4 to use that take to adapt the model and play the result during the session.
Both choices start clear. The speaker can use the text exercise without either choice.
The enrollment gives no subsequent rights to publish, sell, share, retain, or train on the speaker's voice.
The speaker can withdraw even while the model is running.

The selected phrase helps reject unrelated speech. It cannot verify age, identity, rights, liveness, or the absence of other voices.
The local design assumes one adult controls the device. Someone controlling its browser or operating system can capture sound.
Human enrollment and legal review for organizational deployment remain open.

## Maryland and federal enrollment review

Reviewed December 1, 2026. This review concerns the private adult lab and its actual data flow.

- Maryland's online privacy law defines consent as an affirmative choice for a specified use. Bundled general terms do not satisfy that definition. Coverage depends on the controller, thresholds, consumer context, and exemptions. [Consent and definitions](https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText?article=gcl&section=14-4701) · [Thresholds](https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText?article=gcl&section=14-4702) · [Exemptions](https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText?article=gcl&section=14-4703)
- A covered controller must make withdrawal at least as easy as consent. Section 14-4707 also limits sensitive-data processing to what the requested product or service strictly needs. Audio and information derived for identification receive distinct treatment under the definitions. Counsel should assess the actual use. [Controller duties](https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText?article=gcl&section=14-4707) · [Biometric data definition](https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText?article=gcl&section=14-4701)
- Maryland's private-party exception for intercepting a covered communication requires prior consent from every party. Federal law provides a qualified one-party exception. The lab accepts only the speaker's own live reading. If someone else enters, withdraw the take. [Maryland § 10-402(c)(3)](https://mgaleg.maryland.gov/mgawebsite/Laws/StatuteText?article=gcj&section=10-402) · [18 U.S.C. § 2511(2)(d)](https://uscode.house.gov/us/usc/t18/s2511/)
- Federal E-SIGN law recognizes electronic assent for covered transactions and preserves other substantive requirements. A checkbox records a choice within the application. It cannot establish ownership, authority over another person's voice, or permissions outside its text. [15 U.S.C. § 7001(a)–(b)](https://uscode.house.gov/us/usc/t15/s7001/)
- Federal law prohibits deceptive practices affecting commerce. Care4 describes synthesis as experimental because the tests used synthetic voices. [15 U.S.C. § 45(a)(1)](https://uscode.house.gov/us/usc/t15/s45/)

The enrollment grants only the permissions needed for this session. It does not transfer ownership.
Care4 cannot later prove who consented from this session's erased record.
Before agency use, counsel must review likeness rights, the identity of each party, the proposed audience, and any need for durable consent evidence.
A separate agreement and implementation would be needed for publishing or sublicensing a speaker's performance.

## Data and purpose

The launch command starts one private process on IPv4 loopback. A short code pairs the speaker's browser with their terminal.
The browser captures a short take after the speaker starts the microphone. It sends the samples to the process on that device.
The pronunciation comparison may return an uncertain result. The comparison addresses one feature of one English word.
The synthesis branch adapts KittenTTS to the sample and generates a new fixed line. The speaker can hear and reject the imitation.
Only the requesting speaker sees the results. There is no connection from this session to an agency account or assessment.

| Data | Location and use | End of use |
|---|---|---|
| Consent choices and access token | Browser and local process memory, access to this session | Withdrawal, disconnect timeout, session expiry or process exit |
| Microphone samples and acoustic features | Browser and local worker memory, selected analysis or adaptation | Release after processing or terminate the worker on cancellation |
| Fitted parameters and private feedback | Local session memory, private feedback or synthesis | End the session or withdraw |
| Generated speech | Local process and browser memory, labelled private playback | Stop playback or end the session |

The application writes no voice records or training data to disk. It supplies no audio download or backup.
Its cleanup covers application-held data. System memory, device audio capture, and operating system snapshots are outside its control.
Stopping the separate process disables both capabilities. Existing care records require no migration.

## Validation

Use held-out text and a speaker the fitting model has never seen. Compare with the stock voice.
Report pronunciation errors and abstentions separately. Preserve the denominator for failed enrollments.
Measure word preservation independently of acoustic similarity.
Any person-level fidelity claim requires voluntary speaker judgments and blinded listeners.
No production authorization or legal conclusion follows from the local tests. [Operator instructions](../operations/self-voice-lab.md)
