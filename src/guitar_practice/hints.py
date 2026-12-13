"""Conservative tuning hints from an isolated guitar WAV; never changes a score."""

import math

import numpy as np
import soundfile as sf
from scipy import signal


def guitar_hint(path, tonic_hz):
    y, sr = sf.read(path, dtype="float32", always_2d=True)
    mono = y.mean(axis=1)
    if len(mono) < sr * 2:
        return {"suggestedSemitones": None, "reason": "吉他片段过短，请手动试听定调"}
    # Independent windows avoid treating a single sustained chord as the song key.
    hop = max(1, round(sr * 0.3))
    size = round(sr * 0.28)
    nfft = 2 ** math.ceil(math.log2(size * 2))
    freq = np.fft.rfftfreq(nfft, 1 / sr)
    votes = []
    deviations = []
    weights = []
    stride = max(1, len(mono) // (hop * 1600))
    for i in range(0, len(mono) - size + 1, hop * stride):
        frame = mono[i : i + size]
        if np.sqrt(np.mean(frame**2)) < 0.001:
            continue
        spec = np.abs(np.fft.rfft(frame * np.hanning(size), nfft))
        peaks = signal.find_peaks(spec, height=spec.max() * 0.09)[0]
        peaks = peaks[(freq[peaks] >= 68) & (freq[peaks] <= 1000)]
        if not len(peaks):
            continue
        log = np.log(np.maximum(spec, 1.0e-12))
        offset = (
            0.5
            * (log[peaks - 1] - log[peaks + 1])
            / np.minimum(-1.0e-9, log[peaks - 1] - 2 * log[peaks] + log[peaks + 1])
        )
        notes = 69 + 12 * np.log2(
            (peaks + np.clip(offset, -0.5, 0.5)) * sr / (nfft * 440)
        )
        w = spec[peaks] / spec[peaks].sum()
        pc = np.bincount(np.round(notes).astype(int) % 12, weights=w, minlength=12)
        votes.append(pc)
        deviations.extend(notes - np.round(notes))
        weights.extend(w)
    if len(votes) < 12:
        return {"suggestedSemitones": None, "reason": "可用吉他音太少，请手动试听定调"}
    profile = np.array(
        [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
    )
    profiles = np.array([np.roll(profile - profile.mean(), j) for j in range(12)])

    def scores(v):
        v = np.mean(v, axis=0)
        v -= v.mean()
        return (profiles @ v) / (
            np.linalg.norm(v) * np.linalg.norm(profiles[0]) + 1.0e-12
        )

    allscores = scores(votes)
    order = np.argsort(allscores)
    winner = int(order[-1])
    agree = sum(
        int(np.argmax(scores(part))) == winner for part in np.array_split(votes, 3)
    )
    v = np.average(np.exp(2j * np.pi * np.array(deviations)), weights=weights)
    fine = np.angle(v) / (2 * np.pi)
    result = {
        "suggestedSemitones": None,
        "stableWindows": agree,
        "fineTuningCents": round(fine * 100, 1) if abs(v) > 0.55 else None,
    }
    if (
        agree < 3
        or allscores[winner] < 0.70
        or allscores[winner] - allscores[order[-2]] < 0.13
        or abs(v) < 0.55
    ):
        result["reason"] = "各段或调式证据不足，请用目标音与吉他试听定调"
    else:
        tonic_midi = 69 + 12 * np.log2(tonic_hz / 440)
        shift = ((winner + fine - tonic_midi + 6) % 12) - 6
        result.update(
            suggestedSemitones=round(float(shift), 2),
            reason="大调音级模板在三段中一致。请试听确认主音与八度。",
        )
    return result
