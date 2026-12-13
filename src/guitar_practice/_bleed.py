"""Find frames where the detected vocal pitch may belong to the backing."""

import math

import numpy as np
import parselmouth
from scipy.signal import resample_poly


def _analysis_channel(audio, rate):
    audio = np.asarray(audio)
    if audio.ndim == 2:
        mono = audio.mean(axis=1)
        if np.linalg.norm(mono) < 0.3 * np.linalg.norm(audio[:, 0]):
            mono = audio[:, 0]
    else:
        mono = audio
    common = math.gcd(rate, 8000)
    return resample_poly(mono, 8000 // common, rate // common)


def backing_bleed_frames(vocal, backing, rate, times, midi, valid):
    """Return frame evidence; the caller checks persistence over each sung note.

    Pitch agreement alone is common in music. Also require the same narrow-band
    waveform, in phase and at comparable or greater level in the backing.
    """
    result = np.zeros(len(times), dtype=bool)
    if len(vocal) < 0.12 * rate or not np.any(valid):
        return result
    voice = _analysis_channel(vocal, rate)
    rest = _analysis_channel(backing, rate)
    if not np.any(rest):
        return result
    pitch = parselmouth.Sound(rest, 8000).to_pitch_ac(
        time_step=0.01, pitch_floor=40, pitch_ceiling=1000, voicing_threshold=0.48
    )
    # Use a nearest frame: interpolating across an unvoiced gap invents pitches.
    idx = np.rint((times - pitch.x1) / pitch.dx).astype(int)
    in_range = (idx >= 0) & (idx < pitch.n_frames)
    idx = np.clip(idx, 0, pitch.n_frames - 1)
    backing_hz = pitch.selected_array["frequency"][idx]
    vocal_hz = np.exp2((midi - 69) / 12) * 440
    usable = valid & in_range & (backing_hz > 0) & np.isfinite(vocal_hz)
    candidates = np.flatnonzero(usable)
    ratios = vocal_hz[candidates] / backing_hz[candidates]
    harmonic = np.clip(np.rint(ratios), 1, 8)
    candidates = candidates[np.abs(1200 * np.log2(ratios / harmonic)) <= 36]

    # At 8 kHz this window resolves nearby pitches while still tracking strums.
    offsets = np.arange(-256, 256)
    window = np.hanning(len(offsets))
    voice = np.pad(voice, (256, 256))
    rest = np.pad(rest, (256, 256))
    for start in range(0, len(candidates), 128):
        frame = candidates[start : start + 128]
        centers = np.clip(np.rint(times[frame] * 8000).astype(int), 0, len(voice) - 512)
        samples = centers[:, None] + offsets + 256
        v, b = voice[samples], rest[samples]
        wave = window * np.exp((-2j * np.pi / 8000) * vocal_hz[frame, None] * offsets)
        vc, bc = (v * wave).sum(axis=1), (b * wave).sum(axis=1)
        va, ba = np.abs(vc), np.abs(bc)
        # Exclude phase coincidences at a weak/silent fundamental. The coherent
        # projection represents at least a small part of this frame's energy.
        v_floor = 0.06 * np.sqrt((v * v * window).sum(axis=1) * window.sum())
        b_floor = 0.06 * np.sqrt((b * b * window).sum(axis=1) * window.sum())
        result[frame] = (
            (va > v_floor)
            & (ba > b_floor)
            & (va <= 2 * ba)
            & (np.real(vc * bc.conj()) >= np.cos(0.45) * va * ba)
        )
    return result
