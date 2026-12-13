"""Audio invariants on original synthetic inputs. No model download is needed."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from guitar_practice.engine import process_audio


class AudioEngineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.rate = 22050
        t = np.arange(3 * self.rate) / self.rate
        envelope = np.clip((t - 0.25) * 20, 0, 1) * np.clip((2.5 - t) * 20, 0, 1)
        self.voice = (
            envelope
            * (0.14 * np.sin(2 * np.pi * 220 * t) + 0.07 * np.sin(2 * np.pi * 440 * t))
        ).astype("float32")
        self.guitar = np.column_stack(
            [0.04 * np.cos(2 * np.pi * 73 * t), 0.055 * np.cos(2 * np.pi * 109 * t)]
        ).astype("float32")
        self.mix = self.guitar + self.voice[:, None]
        for name, array in (
            ("voice", self.voice),
            ("guitar", self.guitar),
            ("mix", self.mix),
        ):
            sf.write(self.root / (name + ".wav"), array, self.rate, subtype="FLOAT")
        self.score = {
            "phrases": [
                {
                    "chars": [
                        {
                            "char": "a",
                            "notes": [{"start": 0.30, "end": 1.7, "hz": 196.0}],
                        },
                        {
                            "char": "b",
                            "keepOriginal": True,
                            "notes": [{"start": 1.75, "end": 2.48, "hz": 196.0}],
                        },
                    ]
                }
            ]
        }

    def test_split_and_residual_workflows(self):
        for independent in (True, False):
            with self.subTest(independent=independent):
                dst = self.root / ("independent" if independent else "residual")
                result = process_audio(
                    None if independent else self.root / "mix.wav",
                    self.root / "voice.wav",
                    self.score,
                    dst,
                    guitar_path=self.root / "guitar.wav" if independent else None,
                )
                note = result["score"]["phrases"][0]["chars"][0]["notes"][0]
                self.assertGreater(note["delta"], 1.8)
                self.assertLess(abs(note["tunedDelta"]), 0.15)
                guitar = sf.read(dst / "guitar.wav", dtype="float32")[0]
                expected = (
                    self.guitar if independent else self.mix - self.voice[:, None]
                )
                np.testing.assert_array_equal(guitar, expected)
                mix = sf.read(dst / "mix.wav", dtype="float32")[0]
                np.testing.assert_array_equal(
                    mix[: int(0.30 * self.rate)], self.mix[: int(0.30 * self.rate)]
                )
                np.testing.assert_array_equal(
                    mix[int(1.75 * self.rate) :], self.mix[int(1.75 * self.rate) :]
                )

    def test_already_in_tune_stays_bit_identical(self):
        self.score["phrases"][0]["chars"][0]["notes"][0]["hz"] = 220.0
        dst = self.root / "bypass"
        result = process_audio(
            None,
            self.root / "voice.wav",
            self.score,
            dst,
            guitar_path=self.root / "guitar.wav",
        )
        self.assertEqual(result["report"]["noteStatus"]["already_on_target"], 1)
        np.testing.assert_array_equal(
            sf.read(dst / "tuned.wav", dtype="float32")[0], self.voice
        )
        np.testing.assert_array_equal(
            sf.read(dst / "mix.wav", dtype="float32")[0], self.mix
        )


if __name__ == "__main__":
    unittest.main()
