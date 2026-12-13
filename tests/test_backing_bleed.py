"""A separated vocal can contain enough of a plucked string to fool pitch tracking."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from guitar_practice.engine import process_audio


class BackingBleedTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.rate = 24000
        t = np.arange(round(1.8 * self.rate)) / self.rate

        def vowel(start, end, hz, amplitude):
            envelope = np.clip((t - start) / 0.025, 0, 1) * np.clip(
                (end - t) / 0.045, 0, 1
            )
            phase = 2 * np.pi * hz * t + 0.06 * np.sin(2 * np.pi * 5 * t)
            return amplitude * envelope * (np.sin(phase) + 0.5 * np.sin(2 * phase))

        # The vowel at 129 Hz is faint under a sustained 193.5 Hz string. The
        # estimated vocal captures part of that string, including its overtones.
        phase = 2 * np.pi * 193.5 * t
        attack = np.clip((t - 0.09) / 0.012, 0, 1)
        pluck = attack * np.exp(-1.4 * np.maximum(t - 0.09, 0))
        string = pluck * (
            0.20 * np.sin(phase) + 0.24 * np.sin(2 * phase) + 0.08 * np.sin(3 * phase)
        )
        next_note = vowel(0.89, 1.62, 230.0, 0.16)
        estimate = vowel(0.12, 0.64, 129.0, 0.011) + next_note + 0.38 * string
        backing = 0.62 * string + pluck * 0.07 * np.sin(2 * np.pi * 258 * t)
        self.mix = (estimate + backing).astype("float32")
        for name, audio in (
            ("vocal", estimate),
            ("backing", backing),
            ("mix", self.mix),
            ("independent_vocal", vowel(0.12, 0.79, 193.5, 0.11) + next_note),
        ):
            sf.write(self.root / f"{name}.wav", audio, self.rate, subtype="FLOAT")
        self.score = {
            "phrases": [
                {
                    "chars": [
                        {
                            "char": "a",
                            "notes": [{"start": 0.18, "end": 0.74, "hz": 129.0}],
                        },
                        {
                            "char": "b",
                            "notes": [{"start": 0.94, "end": 1.56, "hz": 196.0}],
                        },
                    ]
                }
            ]
        }

    def test_leaked_guitar_stays_in_place_while_clean_off_key_note_is_corrected(self):
        out = self.root / "residual"
        result = process_audio(
            self.root / "mix.wav", self.root / "vocal.wav", self.score, out
        )
        suspect, clean = [c["notes"][0] for c in result["score"]["phrases"][0]["chars"]]
        self.assertEqual(suspect["correctionStatus"], "backing_bleed")
        for key in ("observedHz", "tunedHz", "delta", "tunedDelta"):
            self.assertIsNone(suspect[key], key)
        mixed, _ = sf.read(out / "mix.wav", dtype="float32")
        interior = slice(round(0.185 * self.rate), round(0.735 * self.rate))
        np.testing.assert_array_equal(mixed[interior], self.mix[interior])
        self.assertEqual(clean["correctionStatus"], "corrected")
        self.assertGreater(clean["delta"], 2)
        self.assertLess(abs(clean["tunedDelta"]), 0.25)

    def test_short_string_leak_inside_a_sung_note(self):
        t = np.arange(round(1.5 * self.rate)) / self.rate
        burst = np.clip((t - 0.6) / 0.012, 0, 1) * np.clip((0.8 - t) / 0.012, 0, 1)
        # The same 230 Hz vowel continues through a short string accent.
        # During the accent the leaked string dominates the vocal estimate.
        phase = 2 * np.pi * 230 * t + 0.06 * np.sin(2 * np.pi * 5 * t)
        voice = (0.16 - 0.158 * burst) * (np.sin(phase) + 0.5 * np.sin(2 * phase))
        phase = 2 * np.pi * 193.5 * t
        string = burst * (
            0.32 * np.sin(phase) + 0.26 * np.sin(2 * phase) + 0.1 * np.sin(3 * phase)
        )
        mix = np.float32(voice + string)
        sf.write(self.root / "accent.wav", mix, self.rate, subtype="FLOAT")
        sf.write(
            self.root / "estimate.wav",
            voice + 0.38 * string,
            self.rate,
            subtype="FLOAT",
        )
        note = {"start": 0.16, "end": 1.35, "hz": 196.0}
        score = {"phrases": [{"chars": [{"char": "a", "notes": [note]}]}]}
        out = self.root / "accent-result"
        result = process_audio(
            self.root / "accent.wav", self.root / "estimate.wav", score, out
        )

        self.assertEqual(
            result["score"]["phrases"][0]["chars"][0]["notes"][0]["correctionStatus"],
            "corrected",
        )
        mixed, _ = sf.read(out / "mix.wav", dtype="float32")
        inside_accent = slice(round(0.64 * self.rate), round(0.76 * self.rate))
        np.testing.assert_array_equal(mixed[inside_accent], mix[inside_accent])
        # Both clean sides must be on pitch in the actual rendered PCM.
        for start, end in ((0.2, 0.55), (0.85, 1.30)):
            clean = mixed[round(start * self.rate) : round(end * self.rate)]
            spectrum = np.abs(np.fft.rfft(clean * np.hanning(len(clean))))
            rendered_hz = np.argmax(spectrum) * self.rate / len(clean)
            self.assertAlmostEqual(rendered_hz, note["hz"], delta=3)

    def test_known_independent_stems_can_share_a_pitch(self):
        # With known independent inputs, a voice and a string may genuinely
        # sound the same note. They still need to follow the user's score.
        result = process_audio(
            None,
            self.root / "independent_vocal.wav",
            self.score,
            self.root / "separate",
            guitar_path=self.root / "backing.wav",
        )
        unison = result["score"]["phrases"][0]["chars"][0]["notes"][0]
        self.assertEqual(unison["correctionStatus"], "corrected")
        self.assertGreater(unison["delta"], 5)
        self.assertLess(abs(unison["tunedDelta"]), 0.5)
