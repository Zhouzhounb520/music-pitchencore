"""Recover vocal harmonics when a leaked instrument confuses pitch analysis."""

import numpy as np
import parselmouth
from scipy import signal

from ._bleed import _analysis_channel


def _upper_pitch(voice, cutoff, times, low, high):
    filt = signal.butter(4, cutoff, btype="highpass", fs=8000, output="sos")
    band = signal.sosfiltfilt(filt, voice)
    pitch = parselmouth.Sound(band, 8000).to_pitch_ac(
        time_step=0.01, pitch_floor=low, pitch_ceiling=high, voicing_threshold=0.55
    )
    idx = np.rint((times - pitch.x1) / pitch.dx).astype(int)
    inside = (idx >= 0) & (idx < pitch.n_frames)
    idx = np.clip(idx, 0, pitch.n_frames - 1)
    hz = pitch.selected_array["frequency"][idx]
    valid = inside & (hz > 0) & (pitch.selected_array["strength"][idx] > 0.58)
    return 69 + 12 * np.log2(np.maximum(hz, 0.001) / 440), valid


def _shared_partial(voice, backing, times, hz):
    """Look for a prominent off-harmonic peak also present in the residual."""
    # Limit work on long tied notes; the candidate has already persisted in time.
    take = np.linspace(0, len(times) - 1, min(24, len(times)), dtype=int)
    times, hz = times[take], hz[take]
    i = np.rint(times * 8000).astype(int)[:, None] + np.arange(-256, 256)
    i = np.clip(i, 0, len(voice) - 1)
    window = np.hanning(512)
    # 31–688 Hz covers the lower partials that perturb the full-band tracker.
    bins = np.arange(4, 89)
    v = np.fft.rfft(voice[i] * window, n=1024)[:, bins]
    b = np.fft.rfft(backing[i] * window, n=1024)[:, bins]
    va, ba = abs(v), abs(b)
    freq = bins * 8000 / 1024
    distance = np.abs(freq - np.rint(freq / hz[:, None]) * hz[:, None])
    peak = (va[:, 1:-1] >= va[:, :-2]) & (va[:, 1:-1] > va[:, 2:])
    supported = (
        (distance > np.maximum(24.0, 0.035 * freq))
        & (va > 0.10 * va.max(axis=1, keepdims=True))
        & (ba > 0.20 * va)
        & (np.real(v * b.conj()) > np.cos(0.5) * va * ba)
    )
    return np.count_nonzero(np.any(peak & supported[:, 1:-1], axis=1)) >= 2


def _isolate_note(vocal, output, rate, start, end, times, hz):
    first, last = max(0, round(start * rate)), min(len(vocal), round(end * rate))
    nfft = 8 * max(4, round(0.052 * rate / 8))
    overlap = nfft - nfft // 8
    fade = max(1, min(round(0.006 * rate), (last - first) // 2))
    # Each block has enough context on both ends for overlap-add. Limit the
    # spectral arrays independently of recording and held-note length.
    for i in range(first, last, 2 * rate):
        j = min(last, i + 2 * rate)
        left, right = max(0, i - nfft), min(len(vocal), j + nfft)
        samples = vocal[left:right].T
        freq, tt, spectrum = signal.stft(
            samples, fs=rate, nperseg=nfft, noverlap=overlap
        )
        f0 = np.interp(tt + left / rate, times, hz)
        harmonic = np.rint(freq[:, None] / f0)
        width = (13.0 + 0.024 * freq)[:, None]
        gain = np.exp(-0.5 * ((freq[:, None] - harmonic * f0) / width) ** 2)
        gain *= harmonic >= 1
        _, tone = signal.istft(spectrum * gain, fs=rate, nperseg=nfft, noverlap=overlap)
        pos = np.arange(i, j)
        w = np.minimum(1.0, np.minimum(pos - first, last - 1 - pos) / fade)
        blend = np.sin(0.5 * np.pi * w) ** 2
        clean = tone[:, i - left : j - left].T
        output[i:j] += blend[:, None] * (clean - vocal[i:j])


def refine_harmonics(vocal, backing, rate, raw, notes, low, high):
    """Return a refined stem and count. Notes carry eligible voiced-frame indices."""
    if not notes or len(vocal) < 0.12 * rate:
        return vocal, 0
    voice = _analysis_channel(vocal, rate)
    rest = _analysis_channel(backing, rate)
    if not np.any(rest):
        return vocal, 0
    upper, valid = _upper_pitch(voice, 720, raw.times, low, high)
    other, valid_other = _upper_pitch(voice, 1100, raw.times, low, high)
    agrees = valid & valid_other & (np.abs(upper - other) < 0.55)
    # Strong agreement higher in the spectrum can expose a falsely low F0.
    # Very high overtones alone are ambiguous (e.g. a near-sinusoidal vowel).
    diff = upper - raw.midi
    conflicts = agrees & (diff > 4) & (diff < 21)
    result, count = vocal, 0
    for start, end, voiced in notes:
        conflict = voiced[conflicts[voiced]]
        if len(conflict) < 4 or len(conflict) < 0.30 * len(voiced):
            continue
        hz = 440 * np.exp2((upper[conflict] - 69) / 12)
        if not _shared_partial(voice, rest, raw.times[conflict], hz):
            continue
        a, b = np.searchsorted(raw.times, [start, end])
        center = np.median(upper[conflict])
        reliable = agrees[a:b] & (np.abs(upper[a:b] - center) < 3)
        if np.count_nonzero(reliable) < 4:
            continue
        if count == 0:
            result = vocal.copy()
        contour = 440 * np.exp2((upper[a:b][reliable] - 69) / 12)
        _isolate_note(
            vocal, result, rate, start, end, raw.times[a:b][reliable], contour
        )
        count += 1
    return result, count
