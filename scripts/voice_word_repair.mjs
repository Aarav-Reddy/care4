// Compare the requested words with local recognition of a generated practice sentence.
// Each alignment cell tracks total word edits and edits involving a negative word.
function words(text) {
  return text.toLowerCase().match(/[a-z]+(?:'[a-z]+)*/gu) ?? [];
}
function negative(word) {
  return /^(?:no|not|never|none|neither|nor|nobody|nothing|nowhere|cannot|without)$|n't$/u.test(word);
}
export function comparePracticeWords(expected, heard) {
  const wanted = words(expected);
  const actual = words(heard);
  let row = [{errors:0, negativeEdits:0}];
  const edit = (cell, touchesNegative) =>
    ({errors:cell.errors + 1, negativeEdits:cell.negativeEdits + Number(touchesNegative)});
  const best = (a, b) => a.errors === b.errors
    ? (a.negativeEdits <= b.negativeEdits ? a : b) : (a.errors < b.errors ? a : b);
  for (const word of actual) row.push(edit(row.at(-1), negative(word)));
  for (const word of wanted) {
    const next = [edit(row[0], negative(word))];
    for (const [j, other] of actual.entries()) {
      const substitution = word === other ? row[j] : edit(row[j], negative(word) || negative(other));
      next.push(best(substitution, best(edit(next[j], negative(other)), edit(row[j+1], negative(word)))));
    }
    row = next;
  }
  return {...row.at(-1), words:wanted.length};
}

// Both attempts use the same enrolled speaker. Transfer ownership of only the selected PCM.
// The first attempt stays available if the recognizer has no usable result within its 12-second limit.
export async function preservePracticeWords(text, original, retry, transcribe, stillActive) {
  let keep, alternate;
  try {
    const assess = async audio => {
      if (!stillActive()) throw new Error("Voice profile was revoked");
      if (audio.samples.length > audio.sampleRate * 12) return null;
      const heard = await transcribe(audio);
      if (!stillActive()) throw new Error("Voice profile was revoked");
      return heard ? comparePracticeWords(text, heard) : null;
    };
    const first = await assess(original);
    if (first?.errors) {
      alternate = await retry();
      const second = await assess(alternate);
      if (second && second.negativeEdits <= first.negativeEdits &&
          (second.errors < first.errors || (second.errors === first.errors && second.negativeEdits < first.negativeEdits))) {
        keep = alternate;
      }
    }
    keep ??= original;
    return keep;
  } finally {
    if (keep !== original) original.samples.fill(0);
    if (alternate && keep !== alternate) alternate.samples.fill(0);
  }
}
