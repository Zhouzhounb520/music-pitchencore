"""Generate entirely original, redistributable synthetic vocal and strummed-string stems."""

from pathlib import Path

import numpy as np
import soundfile as sf

from .score import midi_to_hz, pitch_fields, validate, write_score


def make_demo(directory):
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    paths = [
        folder / name
        for name in ("vocal.wav", "guitar.wav", "performance.wav", "score.json")
    ]
    if any(p.exists() for p in paths):
        raise ValueError("示例文件已存在，请换一个目录")
    rate = 44100
    duration = 27.0
    rng = np.random.default_rng(73)
    guitar = np.zeros((round(duration * rate), 2))
    voice = np.zeros(len(guitar))
    chords = [(50, 57, 62, 66), (47, 54, 59, 62), (43, 50, 55, 59), (45, 52, 57, 61)]
    for i, beat in enumerate(np.arange(0.24, duration - 1.5, 0.72)):
        for j, m in enumerate(chords[(i // 4) % 4]):
            start = round((beat + 0.019 * j) * rate)
            t = np.arange(min(round(rate * 1.7), len(guitar) - start)) / rate
            hz = midi_to_hz(m)
            sig = np.zeros_like(t)
            for h in range(1, 10):
                sig += (
                    np.sin(2 * np.pi * h * hz * t + 0.06 * h)
                    * np.exp(-t * (2.5 + 0.32 * h))
                    / (h**1.6)
                )
            sig *= 0.063 * np.minimum(1, t / 0.003)
            sig += 0.006 * rng.standard_normal(len(t)) * np.exp(-t / 0.009)
            guitar[start : start + len(t)] += sig[:, None] * np.array(
                [0.82 + 0.04 * j, 0.98 - 0.04 * j]
            )
    groups = [
        ("轻轻拨弦", [[62], [64], [66], [64, 62]]),
        ("听风回旋", [[62], [66], [67], [66, 64, 62]]),
        ("慢慢抬头", [[64], [62], [59], [62, 64]]),
        ("让歌停留", [[62], [64], [66], [64, 62, 59]]),
    ]
    phrases = []
    for pi, (text, melody) in enumerate(groups):
        chars = []
        for ci, (ch, midis) in enumerate(zip(text, melody)):
            start = round(1.7 + pi * 6 + ci * 1.12, 4)
            length = 1.36 if ci == 3 else 0.90
            notes = []
            for ni, midi in enumerate(midis):
                a = start + length * ni / len(midis)
                b = start + length * (ni + 1) / len(midis)
                notes.append(
                    dict(
                        start=round(a, 5),
                        end=round(b, 5),
                        **pitch_fields(midi_to_hz(midi), midi_to_hz(62)),
                    )
                )
            lo = round(start * rate)
            t = np.arange(round(length * rate)) / rate
            ids = np.minimum((t / length * len(midis)).astype(int), len(midis) - 1)
            misses = np.array(
                [
                    (
                        -1.25
                        if ci == 1
                        else 0.72
                        if ci == 3 and ni == len(midis) - 1
                        else 0.06
                    )
                    for ni in range(len(midis))
                ]
            )
            f = 440 * 2 ** (
                (
                    np.array(midis)[ids]
                    + misses[ids]
                    - 69
                    + 0.10 * np.sin(2 * np.pi * 5.25 * t)
                )
                / 12
            )
            phase = np.cumsum(2 * np.pi * f / rate)
            sound = np.zeros_like(t)
            for h in range(1, 30):
                v = h * f
                formants = (
                    0.18
                    + 2.3 * np.exp(-(((v - 720) / 140) ** 2))
                    + 2.1 * np.exp(-(((v - 1250) / 170) ** 2))
                    + 1.1 * np.exp(-(((v - 2500) / 245) ** 2))
                )
                sound += formants * np.sin(h * phase) / (h**1.13)
            voice[lo : lo + len(t)] += (
                0.23
                * sound
                * np.minimum(1, t / 0.045)
                * np.minimum(1, (length - t) / 0.09)
            )
            chars.append({"char": ch, "notes": notes})
        phrases.append({"chars": chars})
    score = validate(
        dict(
            title="弦上回声（合成示例）",
            tonicHz=midi_to_hz(62),
            duration=duration,
            phrases=phrases,
        )
    )
    stereo = np.column_stack([voice, voice * 0.96])
    for path, audio in zip(paths, [stereo, guitar, stereo + guitar]):
        sf.write(path, audio.astype("float32"), rate, subtype="FLOAT")
    write_score(paths[-1], score)
    return folder
