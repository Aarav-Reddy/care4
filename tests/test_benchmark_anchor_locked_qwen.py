"""Verify the fixed-anchor comparison can select only the registered controls."""

from __future__ import annotations

import unittest

from scripts.benchmark_anchor_locked_qwen import registered_clips


class RegisteredClipTests(unittest.TestCase):
    def test_excludes_the_original_six_reading_baselines(self) -> None:
        sentences = [{"text": "One."}, {"text": "Two."}]
        clips = [
            dict(
                speaker=speaker,
                arm=arm,
                index=index,
                text=item["text"],
                file=f"{speaker}-{arm}-{index}.wav",
            )
            for speaker in ("kokoro", "kitten")
            for arm in ("reference", "base-two", "base-six", "adapt-two", "adapt-six")
            for index, item in enumerate(sentences)
        ]
        source = {"version": 1, "syntheticOnly": True, "clips": clips}
        selected = registered_clips(source, sentences)
        self.assertEqual(len(selected), 8)
        self.assertEqual({arm for _, arm, _ in selected}, {"reference", "base-two"})
        self.assertEqual(selected["kitten", "base-two", 1]["file"], "kitten-base-two-1.wav")
        with self.assertRaisesRegex(ValueError, "Missing first-two control"):
            registered_clips(dict(source, clips=clips[1:]), sentences)
        with self.assertRaisesRegex(ValueError, "duplicate first-two control"):
            registered_clips(dict(source, clips=[*clips, clips[0]]), sentences)
