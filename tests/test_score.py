import tempfile
import unittest
from pathlib import Path

from guitar_practice.score import (
    import_musicxml,
    import_numbered,
    midi_to_hz,
    transpose,
    validate,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ImportScore(unittest.TestCase):
    def test_two_formats_share_the_same_melisma(self):
        hz = midi_to_hz(62)
        manual = import_numbered(EXAMPLES / "first-phrase.tsv", "demo", hz)
        xml = import_musicxml(EXAMPLES / "first-phrase.musicxml", tonic=hz)
        self.assertEqual(len(xml["phrases"]), 1)
        for x, y in zip(
            xml["phrases"][0]["chars"], manual["phrases"][0]["chars"], strict=True
        ):
            self.assertEqual(x["char"], y["char"])
            self.assertEqual(x["notes"], y["notes"])
        moved = transpose(xml, -1.2)
        self.assertAlmostEqual(moved["tonicHz"] / hz, 2 ** (-1.2 / 12))
        self.assertEqual(moved["phrases"][0]["chars"][-1]["notes"][0]["degree"], "2")
        self.assertEqual(xml["tonicHz"], hz)

    def test_overlap_and_unknown_melody_rejected(self):
        score = import_musicxml(EXAMPLES / "first-phrase.musicxml")
        score["phrases"][0]["chars"][1]["notes"][0]["start"] = 1.8
        with self.assertRaises(ValueError):
            validate(score)
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp) / "x.tsv"
            p.write_text(
                "phrase\tlyric\tstart\tend\tdegree\n1\t~\t0\t1\t1\n", encoding="utf-8"
            )
            with self.assertRaises(ValueError):
                import_numbered(p, "demo", 196)
