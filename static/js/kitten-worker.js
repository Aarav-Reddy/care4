// Public, repository-authored English dialogue. Unknown words fail closed.
// Each entry contains US English phonemes and lexical stress for KittenTTS 0.8.
const pronunciations = new Map(`
a ə
about əbˈaʊt
accessibility æksɛsəbˈɪləti
accusation ækjuzˈeɪʃən
acknowledged əknˈɑlɪdʒd
acknowledges əknˈɑlɪdʒɪz
action ˈækʃən
activity æktˈɪvɪti
adding ˈædɪŋ
adjustment ədʒˈʌstmənt
advice ædvˈaɪs
after ˈæftɚ
all ˈɔl
allegation æləɡˈeɪʃən
already ɔlɹˈɛdi
alternative ɔltˈɝnətɪv
an ən
and ænd
another ənˈʌðɚ
answer ˈænsɚ
answered ˈænsɚd
appearance əpˈɪɹəns
appears əpˈɪɹz
applicable ˈæplɪkəbəl
approach əpɹˈoʊtʃ
approved əpɹˈuvd
are ɑɹ
area ˈɛɹiə
as æz
asks ˈæsks
assumption əsˈʌmpʃən
authority əθˈɔɹəti
authorized ˈɔθɚaɪzd
automatic ɔtəmˈætɪk
automatically ɔtəmˈætɪkli
available əvˈeɪləbəl
barrier bˈæɹiɚ
becomes bɪkˈʌmz
before bɪfˈɔɹ
behave bɪhˈeɪv
beyond biˈɑnd
blame blˈeɪm
boundaries bˈaʊndəɹiz
boundary bˈaʊndəɹi
bounded bˈaʊndɪd
but bʌt
calmly kˈɑmli
candidate kˈændɪdət
cannot kˈænɑt
care kˈɛɹ
cause kˈɔz
certainty sˈɝtənti
change tʃˈeɪndʒ
changed tʃˈeɪndʒd
changes tʃˈeɪndʒɪz
changing tʃˈeɪndʒɪŋ
check tʃˈɛk
checked tʃˈɛkt
choice tʃˈɔɪs
claim klˈeɪm
claiming klˈeɪmɪŋ
clarify klˈæɹɪfaɪ
clearly klˈɪɹli
coercive koʊˈɝsɪv
comes kʌmz
communication kəmjunɪkˈeɪʃən
completed kəmplˈitɪd
completes kəmplˈits
completion kəmplˈiʃən
concern kənsˈɝn
concerned kənsˈɝnd
conclusion kənklˈuʒən
confirm kənfˈɝm
confirming kənfˈɝmɪŋ
confirms kənfˈɝmz
conflict kˈɑnflɪkt
conflicting kənflˈɪktɪŋ
conflicts kənflˈɪkts
confrontational kɑnfɹəntˈeɪʃənəl
consider kənsˈɪdɚ
considers kənsˈɪdɚz
context kˈɑntɛkst
continue kəntˈɪnju
continues kəntˈɪnjuz
contributor kəntɹˈɪbjətɚ
controlled kəntɹˈoʊld
conversation kɑnvɚsˈeɪʃən
correction kəɹˈɛkʃən
could kʊd
create kɹiˈeɪt
creates kɹiˈeɪts
critical kɹˈɪtɪkəl
cue kjˈu
current kˈɝənt
customer kˈʌstəmɚ
decision dɪsˈɪʒən
declines dɪklˈaɪnz
describe dɪskɹˈaɪb
described dɪskɹˈaɪbd
describes dɪskɹˈaɪbz
destination dɛstɪnˈeɪʃən
detail dˈiteɪl
diagnosis daɪəɡnˈoʊsɪs
difference dˈɪfɚəns
difficulty dˈɪfɪkəlti
disagreement dɪsəɡɹˈimənt
disclosure dɪsklˈoʊʒɚ
discussion dɪskˈʌʃən
do du
documented dˈɑkjəmɛntɪd
does dʌz
doing dˈuɪŋ
during dˈʊɹɪŋ
element ˈɛləmənt
emotional ɪmˈoʊʃənəl
employment ɪmplˈɔɪmənt
ends ˈɛndz
engaged ɛnɡˈeɪdʒd
engaging ɛnɡˈeɪdʒɪŋ
environmental ɛnvaɪɹənmˈɛntəl
escalated ˈɛskəleɪtɪd
escalation ɛskəlˈeɪʃən
establishing ɪstˈæblɪʃɪŋ
event ɪvˈɛnt
exactly ɪɡzˈæktli
exchange ɪkstʃˈeɪndʒ
exit ˈɛɡzɪt
explains ɪksplˈeɪnz
explicit ɪksplˈɪsɪt
fabricated fˈæbɹɪkeɪtɪd
fact fˈækt
falsifying fˈɔlsɪfaɪɪŋ
familiar fəmˈɪljɚ
family fˈæməli
feeling fˈilɪŋ
final fˈaɪnəl
finish fˈɪnɪʃ
finished fˈɪnɪʃt
firmly fˈɝmli
first fˈɝst
fit fˈɪt
flag flˈæɡ
for fɔɹ
forced fˈɔɹst
found fˈaʊnd
friend fɹˈɛnd
give ɡˈɪv
given ɡˈɪvən
gives ɡˈɪvz
guaranteed ɡɛɹəntˈid
guessing ɡˈɛsɪŋ
handed hˈændɪd
happened hˈæpənd
has hæz
having hˈævɪŋ
here hˈɪɹ
hesitates hˈɛzɪteɪts
hostile hˈɑstəl
how hˈaʊ
human hjˈumən
i aɪ
i'd aɪd
i'm aɪm
i've aɪv
identified aɪdˈɛntɪfaɪd
identifies aɪdˈɛntɪfaɪz
if ɪf
immediate ɪmˈidiət
important ɪmpˈɔɹtənt
improvement ɪmpɹˈuvmənt
in ɪn
incomplete ɪnkəmplˈit
indicates ˈɪndɪkeɪts
inferred ɪnfˈɝd
information ɪnfɚmˈeɪʃən
intent ɪntˈɛnt
interaction ɪntɚˈækʃən
internally ɪntˈɝnəli
interpret ɪntˈɝpɹɪt
intimate ˈɪntəmət
is ɪz
issue ˈɪʃu
it ɪt
item ˈaɪtəm
its ɪts
judgment dʒˈʌdʒmənt
just dʒʌst
known nˈoʊn
label lˈeɪbəl
last lˈæst
leave lˈiv
legal lˈiɡəl
less lˈɛs
let lɛt
let's lɛts
like lˈaɪk
limited lˈɪmɪtɪd
listening lˈɪsənɪŋ
listens lˈɪsənz
local lˈoʊkəl
look lˈʊk
made mˈeɪd
matter mˈætɚ
me mi
medical mˈɛdɪkəl
medication mɛdɪkˈeɪʃən
method mˈɛθəd
missing mˈɪsɪŋ
misunderstanding mɪsʌndɚstˈændɪŋ
moment mˈoʊmənt
more mˈɔɹ
most mˈoʊst
motive mˈoʊtɪv
moves mˈuvz
must mʌst
need nˈid
needed nˈidɪd
new nˈu
next nˈɛkst
no nˈoʊ
non nˈɑn
not nˈɑt
novel nˈɑvəl
objects əbdʒˈɛkts
observed əbzˈɝvd
occurred əkˈɝd
of əv
one wˈʌn
only ˈoʊnli
or ɔɹ
out ˈaʊt
outcome ˈaʊtkʌm
pathway pˈæθweɪ
pause pˈɔz
paused pˈɔzd
pauses pˈɔzɪz
penalty pˈɛnəlti
person pˈɝsən
physical fˈɪzɪkəl
plan plˈæn
please plˈiz
position pəzˈɪʃən
possibility pɑsəbˈɪləti
preference pɹˈɛfɚəns
preferred pɹɪfˈɝd
preparation pɹɛpɚˈeɪʃən
pressure pɹˈɛʃɚ
previously pɹˈiviəsli
privacy pɹˈaɪvəsi
procedure pɹəsˈidʒɚ
prohibited pɹəhˈɪbɪtɪd
proof pɹˈuf
protocol pɹˈoʊtəkɑl
proving pɹˈuvɪŋ
question kwˈɛstʃən
questions kwˈɛstʃənz
real ɹˈiəl
reason ɹˈizən
recipient's ɹɪsˈɪpiənts
recollection ɹɛkəlˈɛkʃən
record ɹˈɛkɚd
recorded ɹɪkˈɔɹdɪd
records ɹɪkˈɔɹdz
reference ɹˈɛfɚəns
referred ɹɪfˈɝd
refusal ɹɪfjˈuzəl
reject ɹɪdʒˈɛkt
rejection ɹɪdʒˈɛkʃən
remain ɹɪmˈeɪn
remains ɹɪmˈeɪnz
remember ɹɪmˈɛmbɚ
repeated ɹɪpˈitɪd
repeats ɹɪpˈits
report ɹɪpˈɔɹt
reported ɹɪpˈɔɹtɪd
reports ɹɪpˈɔɹts
reproduce ɹipɹədˈus
request ɹɪkwˈɛst
requests ɹɪkwˈɛsts
requires ɹɪkwˈaɪɚz
resistant ɹɪzˈɪstənt
resolution ɹɛzəlˈuʃən
resolve ɹɪzˈɑlv
resolves ɹɪzˈɑlvz
resolving ɹɪzˈɑlvɪŋ
respectful ɹɪspˈɛktfəl
respond ɹɪspˈɑnd
responds ɹɪspˈɑndz
response ɹɪspˈɑns
retaliation ɹɪtæliˈeɪʃən
revealed ɹɪvˈild
reveals ɹɪvˈilz
reversible ɹɪvˈɝsəbəl
review ɹɪvjˈu
reviewed ɹɪvjˈud
reviewer ɹɪvjˈuɚ
right ɹˈaɪt
routine ɹutˈin
routines ɹutˈinz
rule ɹˈul
safety sˈeɪfti
says sˈɛz
scenario sənˈɛɹioʊ
scope skˈoʊp
search sˈɝtʃ
selected səlˈɛktɪd
selects səlˈɛkts
separately sˈɛpɚətli
settle sˈɛtəl
simulated sˈɪmjəleɪtɪd
simulation sɪmjəlˈeɪʃən
source sˈɔɹs
speak spˈik
speaking spˈikɪŋ
specific spəsˈɪfɪk
stated stˈeɪtɪd
step stˈɛp
stolen stˈoʊlən
stops stˈɑps
stressor stɹˈɛsɚ
subject sˈʌbdʒɪkt
swallowing swˈɑloʊɪŋ
synthetic sɪnθˈɛtɪk
take tˈeɪk
taken tˈeɪkən
task tˈæsk
thank θæŋk
that ðæt
the ðə
there ðɛɹ
there's ðɛɹz
they ðeɪ
think θɪŋk
this ðɪs
through θɹˈu
time tˈaɪm
timed tˈaɪmd
to tu
toward təwˈɔɹd
transition tɹænzˈɪʃən
treating tɹˈitɪŋ
unauthorized ʌnˈɔθɚaɪzd
uncertain ʌnsˈɝtən
uncertainty ʌnsˈɝtənti
unclear ʌnklˈɪɹ
under ˈʌndɚ
understanding ʌndɚstˈændɪŋ
unexpected ʌnɪkspˈɛktɪd
unexpectedly ʌnɪkspˈɛktɪdli
universal junɪvˈɝsəl
unknowns ʌnnˈoʊnz
unnecessary ʌnnˈɛsəsɛɹi
unresolved ʌnɹɪzˈɑlvd
unsafe ʌnsˈeɪf
unsupported ʌnsəpˈɔɹtɪd
unverified ʌnvˈɛɹəfaɪd
unwell ʌnwˈɛl
unwilling ʌnwˈɪlɪŋ
urgently ˈɝdʒəntli
use jˈuz
uses jˈuzɪz
using jˈuzɪŋ
usual jˈuʒuəl
verified vˈɛɹəfaɪd
visual vˈɪʒuəl
voice vˈɔɪs
wait wˈeɪt
want wˈɑnt
was wʌz
what wʌt
when wɛn
will wɪl
willing wˈɪlɪŋ
with wɪð
within wɪðˈɪn
without wɪðˈaʊt
words wˈɝdz
working wˈɝkɪŋ
would wʊd
yes jˈɛs
you ju
`.trim().split("\n").map((entry) => entry.split(" ")));

// Token indices and input layout from KittenML/KittenTTS tag 0.8 (Apache-2.0).
// The publisher's vocabulary includes repeated symbols; the last index wins.
const alphabet = "$;:,.!?¡¿—…\"«»\"\" " +
  "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz" +
  "ɑɐɒæɓʙβɔɕçɗɖðʤəɘɚɛɜɝɞɟʄɡɠɢʛɦɧħɥʜɨɪʝɭɬɫɮʟɱɯɰŋɳɲɴøɵɸθœɶʘɹɺɾɻʀʁɽʂʃʈʧʉʊʋⱱʌɣɤʍχʎʏʑʐʒʔʡʕʢǀǁǂǃˈˌːˑʼʴʰʱʲʷˠˤ˞↓↑→↗↘'̩'ᵻ";
const tokenIds = new Map(Array.from(alphabet, (symbol, index) => [symbol, index]));
const sampleRate = 24000;

const clearStyle = "PLAIN.STANDARD.CLEAR";
const pronunciationChanges = new Map([
  ["before", "bɪfˈɔː"], ["familiar", "fəmˈɪljə"], ["more", "mˈɔː"],
  ["after", "ˈæftə"], ["for", "fɔː"],
]);
const broadVowels = new Map([
  ["after", "ˈɑːftɚ"], ["answer", "ˈɑːnsɚ"], ["last", "lˈɑːst"], ["task", "tˈɑːsk"],
]);
function validStyle(style) {
  return typeof style === "string" && /^(?:PLAIN|NON_RHOTIC|BROAD_A)\.(?:STANDARD|LONG)\.(?:CLEAR|SOFT_ENDING)$/u.test(style);
}

function prepareText(text, style = clearStyle, resolveWord = null) {
  if (!validStyle(style)) throw new Error("Unsupported delivery");
  if (typeof text !== "string" || text.length > 400 || !/^[a-zA-Z .,!?;:“”’'…-]+$/u.test(text)) {
    throw new Error("Unsupported text");
  }
  const tokens = text.toLowerCase().replaceAll("’", "'").match(/[a-z]+(?:'[a-z]+)*|[^a-z\s]/gu) || [];
  if (!tokens.some((token) => /^[a-z]/u.test(token))) throw new Error("Empty dialogue");
  const phones = tokens.map((token, index) => {
    if (resolveWord && /^[a-z]/u.test(token)) {
      return resolveWord(token, pronunciations.get(token), tokens[index + 1]);
    }
    if (style.startsWith("NON_RHOTIC.") && pronunciationChanges.has(token)) return pronunciationChanges.get(token);
    if (style.startsWith("BROAD_A.") && broadVowels.has(token)) return broadVowels.get(token);
    if (pronunciations.has(token)) return pronunciations.get(token);
    if (token === "-") return " ";
    if (token === "“" || token === "”") return '"';
    if (/^[.,!?;:…]$/u.test(token)) return token;
    throw new Error("Unsupported word");
  }).join(" ");
  // Kitten's Python tokenizer separates Unicode word runs from punctuation.
  const units = phones.match(/[\p{L}\p{N}_]+|[^\p{L}\p{N}_\s]/gu);
  const ids = Array.from(units.join(" "), (phone) => {
    if (!tokenIds.has(phone)) throw new Error("Unknown phoneme");
    return BigInt(tokenIds.get(phone));
  });
  if (ids.length > 508) throw new Error("Too many tokens");
  return BigInt64Array.from([0n, ...ids, 0n]);
}

function renderEnding(samples, text, style) {
  if (!validStyle(style)) throw new Error("Unsupported delivery");
  // Keep every word. Change only the final 220 ms of a few ordinary phrases.
  if (style.endsWith(".SOFT_ENDING") && /\b(?:friend|moment|routines|listening)[.!?,…]?$/iu.test(text)) {
    // The model can leave silence at the end. Anchor the effect to audible speech.
    let end = samples.length;
    while (end > 0 && Math.abs(samples[end - 1]) < 0.009) end--;
    const start = Math.max(0, end - Math.round(0.22 * sampleRate));
    let smooth = samples[start] || 0;
    for (let i = start; i < end; i++) {
      const mix = 0.65 * (i - start) / Math.max(1, end - start - 1);
      smooth += 0.27 * (samples[i] - smooth);
      samples[i] = (1 - mix) * samples[i] + 0.82 * mix * smooth;
    }
  }
  if (style.includes(".LONG.") && /\b(?:please wait|a moment|moment to finish)[.!?,…]?$/iu.test(text)) {
    const withPause = new Float32Array(samples.length + Math.round(0.24 * sampleRate));
    withPause.set(samples);
    return withPause;
  }
  return samples;
}

async function createSynthesizer(ort, model, preset) {
  if (!(preset instanceof Float32Array) || preset.length !== 400 * 256) {
    throw new Error("Unexpected preset format");
  }
  const session = await ort.InferenceSession.create(model, {
    executionProviders: ["wasm"],
    logSeverityLevel: 4,
  });
  async function synthesize(text, style = clearStyle, conditioning = null, speed = 0.8, resolveWord = null) {
    const ids = prepareText(text, style, resolveWord);
    const row = Math.min(text.length, 399) * 256;
    const voice = conditioning ?? preset.subarray(row, row + 256);
    if (!(voice instanceof Float32Array) || voice.length !== 256 || !voice.every(Number.isFinite) ||
        !Number.isFinite(speed) || speed < 0.55 || speed > 1.2) {
      throw new Error("Invalid voice conditioning");
    }
    const inputs = {
      input_ids: new ort.Tensor("int64", ids, [1, ids.length]),
      style: new ort.Tensor("float32", voice, [1, 256]),
      speed: new ort.Tensor("float32", Float32Array.of(speed), [1]),
    };
    let outputs;
    let wave;
    try {
      outputs = await session.run(inputs);
      wave = outputs[session.outputNames[0]].data;
      // Kitten 0.8 reserves the final 5000 samples for a trailing synthesis artifact.
      if (!(wave instanceof Float32Array) || wave.length <= 5000 || wave.length > sampleRate * 60) {
        throw new Error("Unexpected audio output");
      }
      const samples = wave.slice(0, -5000);
      if (!samples.every(Number.isFinite)) throw new Error("Invalid samples");
      return { samples: renderEnding(samples, text, style), sampleRate };
    } finally {
      if (wave instanceof Float32Array) wave.fill(0);
      for (const tensor of Object.values(inputs)) tensor.dispose();
      for (const tensor of Object.values(outputs || {})) tensor.dispose();
    }
  }
  synthesize.close = () => session.release();
  return synthesize;
}

// These are public, version-pinned files. Do not pass dialogue to fetch or ORT asset resolution.
async function readPinnedAsset(path, length, digest) {
  const url = new URL(path, self.location.href);
  const response = await fetch(url, { mode: "same-origin", redirect: "error" });
  if (!response.ok || response.url !== url.href ||
      response.headers.get("Content-Length") !== String(length)) {
    throw new Error("Voice asset unavailable");
  }
  const bytes = await response.arrayBuffer();
  if (bytes.byteLength !== length) throw new Error("Unexpected voice asset size");
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  const observed = Array.from(hash, (byte) => byte.toString(16).padStart(2, "0")).join("");
  if (observed !== digest) throw new Error("Unexpected voice asset digest");
  return bytes;
}

async function loadEngine() {
  const [ort, model, preset, wasm] = await Promise.all([
    import("./ort.wasm.min.mjs"),
    readPinnedAsset("./model.onnx", 24369971,
      "f7b0afcbee92870b32b8e0276d855b954dc25470c9f051b376ac7eee537c76fc"),
    readPinnedAsset("./preset.f32", 409600,
      "5e0b649453ac74ca91dfc6730fb318567fc34a24bca9e910cdb39f07e611a83f"),
    readPinnedAsset("./ort-wasm-simd-threaded.wasm", 12361745,
      "be0e129949062ad50290ef94683fac8be5bb6156f709e030b7a5f1661a2f6c17"),
  ]);
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.proxy = false;
  ort.env.wasm.wasmPaths = {
    mjs: new URL("./ort-wasm-simd-threaded.mjs", self.location.href).href,
  };
  ort.env.wasm.wasmBinary = new Uint8Array(wasm);
  ort.env.logLevel = "fatal";
  return createSynthesizer(ort, new Uint8Array(model), new Float32Array(preset));
}

if (typeof WorkerGlobalScope !== "undefined" && self instanceof WorkerGlobalScope) {
  let engine;
  let busy = false;
  self.onmessage = async ({ data }) => {
    if (busy) {
      self.postMessage({ error: true });
      return;
    }
    busy = true;
    try {
      // Validate before loading runtime assets. Dialogue never enters an asset URL.
      prepareText(data?.text, data?.style);
      engine ??= loadEngine();
      const reply = await (await engine)(data.text, data.style);
      self.postMessage(reply, [reply.samples.buffer]);
    } catch {
      self.postMessage({ error: true });
    } finally {
      busy = false;
    }
  };
}

// The dependency-free Node test suite exercises the text boundary without model files.
if (typeof module === "object" && module.exports) {
  module.exports = { prepareText, renderEnding, createSynthesizer, lexicalPronunciation: word => pronunciations.get(word) };
}
