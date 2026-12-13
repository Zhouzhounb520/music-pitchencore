"""Synchronized A/B listening with the identical backing at a shared playback gain."""

import base64
import json
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf


def build_comparison(folder, score, ffmpeg):
    folder = Path(folder)

    def load(name):
        return sf.read(str(folder / "tracks" / name), always_2d=True, dtype="float32")

    vocal, rate = load("orig.wav")
    guitar, _ = load("guitar.wav")
    corrected, _ = load("mix.wav")
    original = vocal + guitar
    gain = min(
        1.0,
        0.94
        / max(0.001, float(np.abs(original).max()), float(np.abs(corrected).max())),
    )
    audio = {}
    for name, sound in [("original", original), ("corrected", corrected)]:
        dat = folder / (".ab-" + name + ".mp3")
        subprocess.run(
            [
                str(ffmpeg),
                "-v",
                "error",
                "-y",
                "-f",
                "f32le",
                "-ar",
                str(rate),
                "-ac",
                str(sound.shape[1]),
                "-i",
                "pipe:0",
                "-c:a",
                "libmp3lame",
                "-ar",
                "44100",
                "-b:a",
                "160k",
                str(dat),
            ],
            input=(gain * sound).astype("<f4").tobytes(),
            check=True,
        )
        audio[name] = base64.b64encode(dat.read_bytes()).decode("ascii")
        dat.unlink()
    dataset = {
        "title": score["title"],
        "phrases": [(p["text"], p["start"]) for p in score["phrases"]],
        "audio": audio,
    }
    template = Path(__file__).with_name("compare.html").read_text(encoding="utf-8")
    encoded = json.dumps(dataset, ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    (folder / "compare.html").write_text(
        template.replace("@@DATA@@", encoded), encoding="utf-8"
    )
