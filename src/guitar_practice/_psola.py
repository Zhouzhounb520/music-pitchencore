"""Pitch-synchronous overlap-add with shared pulse positions across channels."""

import numpy as np
import parselmouth
from parselmouth.praat import call


def pulse_trains(audio, rate, low, high):
    reference = audio.mean(axis=1)
    if np.linalg.norm(reference) < 0.3 * np.linalg.norm(audio[:, 0]):
        reference = audio[:, 0]
    sound = parselmouth.Sound(reference, sampling_frequency=rate)
    pitch = sound.to_pitch_cc(
        time_step=0.005,
        pitch_floor=low,
        pitch_ceiling=high,
        very_accurate=True,
        silence_threshold=0.015,
        voicing_threshold=0.46,
    )
    pulses = call(call([sound, pitch], "To PointProcess (cc)"), "To Matrix").values[0]
    if len(pulses) < 3:
        return []
    # A pause or noise patch has no pitch marks. Use the tracked local period
    # as well as the absolute floor to protect high-pitched consonant boundaries.
    intervals = np.diff(pulses)
    midpoint = (pulses[:-1] + pulses[1:]) / 2
    tracked = np.interp(midpoint, pitch.xs(), pitch.selected_array["frequency"])
    split = (
        (intervals > 1.55 / low)
        | (intervals * tracked > 1.65)
        | ((tracked < low * 0.8) & (intervals > 1.05 / low))
    )
    return [
        group
        for group in np.split(pulses, np.flatnonzero(split) + 1)
        if len(group) >= 4
    ]


def render_train(audio, target, rate, marks, curve_t, curve_s):
    shifts = np.interp(marks, curve_t, curve_s, left=0.0, right=0.0)
    if np.max(np.abs(shifts)) < 0.005:
        return False
    # Measure phase in cycles of the actual pulse train, which preserves vibrato.
    ratios = np.exp2(shifts / 12.0)
    phase = np.r_[0.0, np.cumsum(0.5 * (ratios[:-1] + ratios[1:]))]
    # Where possible close the phase at the end, keeping boundary blending
    # transparent. Limit the resulting pitch error to about five cents.
    closure = np.round(phase[-1]) - phase[-1]
    movable = np.minimum(1.0, np.abs(shifts[:-1]) / 0.15)
    if movable.sum() > 0 and abs(closure) <= 0.0028 * movable.sum():
        phase[1:] += np.cumsum(movable * (closure / movable.sum()))
    out_marks = np.interp(
        np.arange(int(np.floor(phase[-1] + 1.0e-7)) + 1), phase, marks
    )
    if len(out_marks) < 3:
        return False
    source_samples = np.rint(marks * rate - 0.5).astype(int)
    centers = np.rint(out_marks * rate - 0.5).astype(int)
    # Choose a complete input cycle centered at the nearest real glottal pulse.
    right = np.searchsorted(marks, out_marks).clip(1, len(marks) - 1)
    nearest = np.where(
        out_marks - marks[right - 1] < marks[right] - out_marks, right - 1, right
    )
    source_intervals = np.diff(source_samples)
    out_intervals = np.diff(centers)
    lo = max(0, source_samples[0])
    hi = min(len(audio), source_samples[-1] + 1)
    if hi <= lo:
        return False
    weights = np.zeros(hi - lo)
    wet = np.zeros_like(audio[lo:hi])
    for j, (center, idx) in enumerate(zip(centers, nearest)):
        original = source_samples[idx]
        left = max(source_intervals[max(0, idx - 1)], out_intervals[max(0, j - 1)])
        right = max(
            source_intervals[min(idx, len(source_intervals) - 1)],
            out_intervals[min(j, len(out_intervals) - 1)],
        )
        start = max(lo, center - left, center - original)
        end = min(hi, center + right + 1, center + len(audio) - original)
        if end <= start:
            continue
        offset = np.arange(start - center, end - center)
        window = 0.5 + 0.5 * np.cos(np.pi * offset / np.where(offset < 0, left, right))
        block = slice(start - lo, end - lo)
        wet[block] += (
            audio[start + original - center : end + original - center] * window[:, None]
        )
        weights[block] += window
    valid = weights > 1.0e-8
    wet[valid] /= weights[valid, None]
    # Crossfade only at voiced boundaries. Fricatives and breaths retain the
    # exact original samples, and both stereo channels share the same pulses.
    edge = min(max(1, round(rate * 0.010)), max(1, (hi - lo) // 3))
    ramp = np.sin(np.linspace(0.0, np.pi / 2, edge)) ** 2
    blend = valid.astype(float)
    blend[:edge] *= ramp
    blend[-edge:] *= ramp[::-1]
    target[lo:hi] = audio[lo:hi] + blend[:, None] * (wet - audio[lo:hi])
    return True


def shift_voice(audio, rate, curve_t, curve_s, low=65.0, high=650.0):
    output = audio.copy()
    groups = pulse_trains(audio, rate, low, high)
    changed = 0
    for marks in groups:
        shifts = np.interp(marks, curve_t, curve_s, left=0.0, right=0.0)
        active = np.flatnonzero(np.abs(shifts) >= 0.005)
        if len(active) == 0:
            continue
        # Restart phase after extended passages with no correction so that dry
        # and wet stems null exactly there, even inside a sustained voiced run.
        for part in np.split(
            active, np.flatnonzero(np.diff(marks[active]) > 0.075) + 1
        ):
            start = max(0, part[0] - 2)
            end = min(len(marks), part[-1] + 3)
            if end - start >= 4:
                changed += render_train(
                    audio, output, rate, marks[start:end], curve_t, curve_s
                )
    return output, {
        "sample_rate": rate,
        "samples": len(output),
        "voiced_groups": len(groups),
        "processed_groups": int(changed),
    }
