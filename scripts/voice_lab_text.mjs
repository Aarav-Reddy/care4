// Local dictionary additions for private practice. Existing reviewed scripts use their original tokenizer.
import kitten from "../static/js/kitten-worker.js";

const additional = new Map(`
ask ˈæsk
asked ˈæskt
bath bˈæθ
basket bˈæskɪt
bathroom bˈæθɹum
bed bˈɛd
bell bˈɛl
blanket blˈæŋkɪt
blue blˈu
book bˈʊk
break bɹˈeɪk
bring bɹˈɪŋ
button bˈʌtən
by bˈaɪ
call kˈɔl
can kæn
can't kænt
card kˈɑɹd
chair tʃˈɛɹ
class klˈæs
clock klˈɑk
close klˈoʊz
cloth klˈɔθ
coat kˈoʊt
coffee kˈɔfi
cold kˈoʊld
come kˈʌm
comfortable kˈʌmftɚbəl
couldn't kˈʊdənt
cup kˈʌp
day dˈeɪ
desk dˈɛsk
dinner dˈɪnɚ
don't dˈoʊnt
door dˈɔɹ
down dˈaʊn
drink dɹˈɪŋ
early ˈɝli
each ˈitʃ
enough ɪnˈʌf
evening ˈivnɪŋ
every ˈɛvɹi
fall fˈɔl
far fˈɑɹ
feel fˈil
feet fˈit
five fˈaɪv
floor flˈɔɹ
food fˈud
foot fˈʊt
four fˈɔɹ
fresh fɹˈɛʃ
from fɹʌm
glass ɡlˈæs
glasses ɡlˈæsɪz
go ɡˈoʊ
good ɡˈʊd
green ɡɹˈin
half hˈæf
hall hˈɔl
hand hˈænd
hands hˈændz
have hæv
hear hˈɪɹ
hello həlˈoʊ
help hˈɛlp
her hɚ
hold hˈoʊld
home hˈoʊm
hot hˈɑt
hour ˈaʊɚ
hurt hˈɝt
ice ˈaɪs
into ˈɪntu
it's ɪts
keep kˈip
kitchen kˈɪtʃən
lamp lˈæmp
left lˈɛft
light lˈaɪt
listen lˈɪsən
lunch lˈʌntʃ
mask mˈæsk
may mˈeɪ
minute mˈɪnɪt
minutes mˈɪnɪts
morning mˈɔɹnɪŋ
mouth mˈaʊθ
move mˈuv
music mjˈuzɪk
my maɪ
name nˈeɪm
near nˈɪɹ
needs nˈidz
never nˈɛvɚ
night nˈaɪt
now nˈaʊ
nurse nˈɝs
off ˈɔf
often ˈɔfən
okay oʊkˈeɪ
on ɑn
once wˈʌns
open ˈoʊpən
other ˈʌðɚ
our ˈaʊɚ
over ˈoʊvɚ
pain pˈeɪn
paper pˈeɪpɚ
pass pˈæs
past pˈæst
path pˈæθ
phone fˈoʊn
pick pˈɪk
pill pˈɪl
pillow pˈɪloʊ
place plˈeɪs
put pˈʊt
quiet kwˈaɪət
read ɹˈid
ready ɹˈɛdi
red ɹˈɛd
rest ɹˈɛst
ring ɹˈɪŋ
room ɹˈum
safe sˈeɪf
same sˈeɪm
seat sˈit
see sˈi
set sˈɛt
sheet ʃˈit
shoe ʃˈu
shoes ʃˈuz
should ʃʊd
show ʃˈoʊ
sit sˈɪt
six sˈɪks
sleep slˈip
slow slˈoʊ
slowly slˈoʊli
small smˈɔl
so sˈoʊ
some sˈʌm
soup sˈup
spoon spˈun
stand stˈænd
start stˈɑɹt
stay stˈeɪ
still stˈɪl
stop stˈɑp
sure ʃˈʊɹ
table tˈeɪbəl
tea tˈi
tell tˈɛl
ten tˈɛn
their ðɛɹ
then ðɛn
these ðiz
three θɹˈi
today tədˈeɪ
together təɡˈɛðɚ
tomorrow təmˈɑɹoʊ
towel tˈaʊəl
tray tɹˈeɪ
try tɹˈaɪ
turn tˈɝn
two tˈu
until əntˈɪl
up ˈʌp
us ʌs
walk wˈɔk
walking wˈɔkɪŋ
warm wˈɔɹm
wash wˈɑʃ
water wˈɔtɚ
we wi
well wˈɛl
where wˈɛɹ
which wɪtʃ
white wˈaɪt
who hˈu
window wˈɪndoʊ
won't wˈoʊnt
yellow jˈɛloʊ
yet jˈɛt
your jʊɹ
`.trim().split("\n").map(line => line.split(" ")));

const clusters = new Map(Object.entries({
  "tion":"ʃən", "sion":"ʒən", "tch":"tʃ", "dge":"dʒ", "igh":"aɪ", "air":"ɛɹ", "ear":"ɪɹ",
  "ch":"tʃ", "sh":"ʃ", "th":"θ", "ph":"f", "ng":"ŋ", "ck":"k", "qu":"kw", "wh":"w",
  "ee":"i", "ea":"i", "ai":"eɪ", "ay":"eɪ", "oi":"ɔɪ", "oy":"ɔɪ", "oo":"u", "ow":"aʊ",
  "ou":"aʊ", "oa":"oʊ", "aw":"ɔ", "au":"ɔ", "ar":"ɑɹ", "er":"ɚ", "ir":"ɝ", "ur":"ɝ", "or":"ɔɹ",
}));
const short = {a:"æ", e:"ɛ", i:"ɪ", o:"ɑ", u:"ʌ"};
const long = {a:"eɪ", e:"i", i:"aɪ", o:"oʊ", u:"ju"};
const consonants = {b:"b", c:"k", d:"d", f:"f", g:"ɡ", h:"h", j:"dʒ", k:"k", l:"l", m:"m", n:"n", p:"p", q:"k", r:"ɹ", s:"s", t:"t", v:"v", w:"w", x:"ks", y:"j", z:"z"};

// English spelling is ambiguous. This bounded fallback is used only for words outside the local lexicons.
function estimateWord(word) {
  let source = word.replaceAll("'", "").replace(/^(?:kn|wr|gn)/u, start => start[1]);
  const silentE = source.length > 3 && /[aeiou][^aeiouy]e$/u.test(source);
  if (silentE) source = source.slice(0, -1);
  let phones = "";
  for (let i = 0; i < source.length;) {
    let group = "";
    for (const length of [4, 3, 2]) {
      const letters = source.slice(i, i + length);
      if (letters.length === length && clusters.has(letters)) { group = letters; break; }
    }
    if (group) { phones += clusters.get(group); i += group.length; continue; }
    const c = source[i];
    if (Object.hasOwn(short, c)) phones += (silentE && i === source.length - 2 ? long : short)[c];
    else if (c === "y" && i === source.length - 1 && i > 0) phones += source.length < 4 ? "aɪ" : "i";
    else if (c === "c" && /[eiy]/u.test(source[i + 1] || " ")) phones += "s";
    else if (c === "g" && /[eiy]/u.test(source[i + 1] || " ")) phones += "dʒ";
    else if (!i || c !== source[i - 1]) phones += consonants[c];
    i++;
  }
  return phones.replace(/[æɛɪɑʌiuaɔoəɚɝ]/u, v => "ˈ" + v);
}
export function basePracticePhones(word) {
  return kitten.lexicalPronunciation(word) ?? additional.get(word) ?? estimateWord(word);
}

export function validatePracticeText(text) {
  if (typeof text !== "string" || !text.length || text.length > 120 ||
      !/^[A-Za-z .,!?'-]+$/u.test(text) || !/^[A-Za-z]/u.test(text.trim()) ||
      /(^|[^a-z])'|'([^a-z]|$)|-{2}|[.,!?]{2}/iu.test(text)) throw new Error("Invalid practice sentence");
  const words = text.toLowerCase().match(/[a-z]+(?:'[a-z]+)*/gu);
  if (!words?.length || words.length > 20 || words.some(word => word.length > 24)) throw new Error("Invalid practice sentence");
  kitten.prepareText(text, undefined, basePracticePhones);
  return text.trim();
}
