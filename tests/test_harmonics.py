"""A string can make the vocal tracker choose a subharmonic of the singer."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from guitar_practice.engine import process_audio


class VocalHarmonicsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.rate = 24000
        t = np.arange(round(1.9 * self.rate)) / self.rate
        envelope = np.clip((t - 0.14) / 0.035, 0, 1) * np.clip((1.2 - t) / 0.045, 0, 1)
        phase = 2 * np.pi * 224 * t + 0.07 * np.sin(2 * np.pi * 4 * t)
        partials = [0.8, 0.85, 0.4, 0.75, 0.83, 0.6, 0.43, 0.35, 0.17]
        voice = (
            0.065
            * envelope
            * sum(
                level * np.sin(order * phase + 0.12 * order)
                for order, level in enumerate(partials, 1)
            )
        )
        self.low = envelope * (
            0.22 * np.sin(2 * np.pi * 111 * t)
            + 0.12 * np.sin(2 * np.pi * 333 * t + 0.4)
        )
        self.estimate = (voice + self.low).astype("float32")
        self.other = 0.15 * np.sin(2 * np.pi * 83 * t + 0.2)
        self.note = {"start": 0.21, "end": 1.15, "hz": 196.0}

    def render(self, backing):
        mix = (self.estimate + backing).astype("float32")
        sf.write(self.folder / "mix.wav", mix, self.rate, subtype="FLOAT")
        sf.write(self.folder / "vocal.wav", self.estimate, self.rate, subtype="FLOAT")
        score = {"phrases": [{"chars": [{"char": "a", "notes": [self.note]}]}]}
        result = process_audio(
            self.folder / "mix.wav",
            self.folder / "vocal.wav",
            score,
            self.folder / "out",
        )
        return result, mix

    def tone_level(self, waveform, hz):
        segment = waveform[round(0.37 * self.rate) : round(0.90 * self.rate)]
        hann = np.hanning(len(segment))
        oscillator = np.exp(-2j * np.pi * hz * np.arange(len(segment)) / self.rate)
        return 2 * abs(np.sum(segment * hann * oscillator)) / hann.sum()

    def test_tunes_the_sung_harmonics_and_preserves_the_low_string(self):
        backing = self.other + 0.34 * self.low
        result, original = self.render(backing)
        note = result["score"]["phrases"][0]["chars"][0]["notes"][0]
        self.assertEqual(result["report"]["harmonicRefinedNotes"], 1)
        self.assertAlmostEqual(note["observedHz"], 224, delta=2)
        self.assertAlmostEqual(note["tunedHz"], 196, delta=2)
        fixed = sf.read(self.folder / "out/mix.wav", dtype="float32")[0]
        voice = fixed - backing
        self.assertGreater(self.tone_level(voice, 196), 3 * self.tone_level(voice, 224))
        string_ratio = self.tone_level(voice, 111) / self.tone_level(
            original - backing, 111
        )
        self.assertAlmostEqual(string_ratio, 1, delta=0.05)
        np.testing.assert_array_equal(fixed[:4000], original[:4000])
        np.testing.assert_array_equal(
            sf.read(self.folder / "out/orig.wav", dtype="float32")[0], self.estimate
        )

    def test_a_low_voice_with_strong_upper_harmonics_is_not_reclassified(self):
        # Same spectrum in the vocal, but the low tone has no matching partial
        # in the accompaniment. A strong upper register alone is insufficient.
        result, _ = self.render(self.other)
        self.assertEqual(result["report"]["harmonicRefinedNotes"], 0)
        note = result["score"]["phrases"][0]["chars"][0]["notes"][0]
        self.assertAlmostEqual(note["observedHz"], 112, delta=2)
