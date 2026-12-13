"""Offline, score-directed correction of a time-aligned vocal recording."""

import copy
import json
import math
import shutil
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import parselmouth
import soundfile as sf
from scipy import ndimage, signal

from ._bleed import backing_bleed_frames
from ._harmonics import refine_harmonics
from ._psola import shift_voice
from .media_process import run_tool


def _read(path, ffmpeg, ffprobe):
    path = Path(path)
    if path.suffix.lower() in {".wav", ".wave", ".aif", ".aiff", ".flac"}:
        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    else:
        info = json.loads(
            run_tool(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=sample_rate,channels,start_time,duration:format=start_time",
                    "-of",
                    "json",
                    path,
                ]
            ).stdout
        )
        if not info["streams"]:
            raise ValueError(f"No audio stream in {path}")
        stream = info["streams"][0]
        rate, channels = int(stream["sample_rate"]), int(stream["channels"])
        if channels not in (1, 2):
            raise ValueError("Use a mono or stereo performance.")
        # Preserve packet gaps and a delayed audio start on the container timeline.
        # AAC decoder padding must not extend the declared stream endpoint.
        start = float(stream.get("start_time", 0)) - float(
            info.get("format", {}).get("start_time", 0)
        )
        length = stream.get("duration")
        filters = "aresample=async=1:min_hard_comp=0.001:first_pts=0"
        trim = []
        if length not in (None, "N/A"):
            duration = start + float(length)
            filters += ",apad"
            trim = ["-t", f"{duration:.9f}"]
        raw = run_tool(
            [
                ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-copyts",
                "-start_at_zero",
                "-i",
                path,
                "-map",
                "0:a:0",
                "-af",
                filters,
                *trim,
                "-c:a",
                "pcm_f32le",
                "-f",
                "f32le",
                "-",
            ]
        ).stdout
        data = np.frombuffer(raw, dtype="<f4").reshape(-1, channels)
    if not len(data) or data.shape[1] not in (1, 2) or not np.isfinite(data).all():
        raise ValueError(f"Expected finite, nonempty mono or stereo audio: {path}")
    return data, rate


def _read_aligned(path, rate, length, ffmpeg, ffprobe):
    samples, sr = _read(path, ffmpeg, ffprobe)
    if sr != rate:
        div = math.gcd(rate, sr)
        samples = signal.resample_poly(samples, rate // div, sr // div, axis=0)
    if abs(len(samples) - length) > round(0.12 * rate):
        raise ValueError(f"Stem is not the same timeline length as the source: {path}")
    if len(samples) > length:
        return samples[:length]
    return np.pad(samples, ((0, length - len(samples)), (0, 0)))


def _separate(mix, rate, temp):
    import importlib.util

    if importlib.util.find_spec("demucs") is None:
        raise RuntimeError(
            "Mixed recording needs the optional demucs separator. "
            "Install the separation extra or provide a pre-separated vocal stem."
        )
    name = "performance"
    pcm = temp / (name + ".wav")
    sf.write(str(pcm), mix, rate, subtype="FLOAT")
    run_tool(
        [
            sys.executable,
            "-m",
            "demucs.separate",
            "-n",
            "htdemucs",
            # Keep the alignment of the separation windows repeatable on reruns.
            "--shifts",
            "0",
            "--two-stems",
            "vocals",
            "--float32",
            "--clip-mode",
            "clamp",
            "-o",
            temp,
            pcm,
        ]
    )
    return temp / "htdemucs" / name / "vocals.wav"


@dataclass
class Track:
    times: np.ndarray
    midi: np.ndarray
    valid: np.ndarray
    level: np.ndarray

    def trace(self):
        return [
            [
                round(float(self.times[i]), 3),
                round(float(self.midi[i]), 3) if self.valid[i] else None,
            ]
            for i in range(0, len(self.times), 3)
        ]


def _track(audio, rate, low, high):
    mono = np.mean(audio, axis=1, dtype=np.float32)
    if np.linalg.norm(mono) < 0.3 * np.linalg.norm(audio[:, 0]):
        mono = audio[:, 0]
    div = math.gcd(rate, 16000)
    mono = signal.resample_poly(mono, 16000 // div, rate // div)
    if len(mono) < 1200:
        mono = np.pad(mono, (0, 1200 - len(mono)))
    pitch = parselmouth.Sound(mono, 16000).to_pitch_ac(
        time_step=0.01,
        pitch_floor=low,
        pitch_ceiling=high,
        silence_threshold=0.018,
        voicing_threshold=0.48,
    )
    t = pitch.xs()
    freq = pitch.selected_array["frequency"]
    level = np.sqrt(
        np.maximum(0.0, ndimage.uniform_filter1d(mono * mono, 320))[
            np.clip(np.rint(t * 16000).astype(int), 0, len(mono) - 1)
        ]
    )
    valid = (
        (freq >= low)
        & (freq <= high)
        & (pitch.selected_array["strength"] >= 0.48)
        & (level > max(0.00015, np.percentile(level, 85) * 0.025))
    )
    midi = 69 + 12 * np.log2(np.maximum(freq, 0.001) / 440.0)
    if valid.any():
        smooth = ndimage.median_filter(
            np.interp(t, t[valid], midi[valid]), 7, mode="nearest"
        )
        valid &= np.abs(midi - smooth) < 7.5
    return Track(t, midi, valid, level)


def _center(track, indices):
    levels = np.minimum(track.level[indices], np.percentile(track.level[indices], 75))
    values = track.midi[indices]
    order = np.argsort(values)
    weights = levels[order]
    return float(
        np.interp(
            0.5 * weights.sum(), np.cumsum(weights) - 0.5 * weights, values[order]
        )
    )


def _segment(track, start, end):
    t = track.times
    dur = end - start
    a = np.searchsorted(t, start + min(0.048, 0.17 * dur))
    b = np.searchsorted(t, end - min(0.038, 0.13 * dur))
    return np.flatnonzero(track.valid[a:b]) + a, max(1, b - a)


def _backing_dominates(bleed, voiced):
    count = np.count_nonzero(bleed[voiced])
    return count >= 6 and 3 * count >= 2 * len(voiced)


def _estimate(track, note):
    indices, count = _segment(track, note["start"], note["end"])
    if len(indices) < 3 or len(indices) / count < 0.30:
        return None
    return _center(track, indices)


def _display_pitch(track, note):
    """Avoid quoting a single frequency for a rapid turn or a wide slide."""
    indices, count = _segment(track, note["start"], note["end"])
    if (
        note.get("ornament")
        or note.get("short")
        or len(indices) < 4
        or len(indices) / count < 0.40
    ):
        return None
    q1, q3 = np.percentile(track.midi[indices], [25, 75])
    if q3 - q1 > 3:
        note["variable"] = True
        return None
    if q3 - q1 > 1.4:
        note["variable"] = True
    return _center(track, indices)


def _sample_mask(length, rate, ranges):
    drywet = np.zeros(length, dtype=np.float32)
    # Fade only at the boundaries of genuinely edited regions: adjacent notes
    # belong to the same voiced passage. Preserve every unselected sample.
    merged = []
    for a, b in ranges:
        left, right = max(0, round(rate * a)), min(length, round(rate * b))
        if right <= left:
            continue
        if merged and left <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    for left, right in merged:
        drywet[left:right] = 1
        edge = min(round(rate * 0.006), (right - left) // 2)
        if edge:
            fade = np.sin(np.linspace(0, np.pi / 2, edge)) ** 2
            drywet[left : left + edge] = fade
            drywet[right - edge : right] = fade[::-1]
    return drywet


def _match_level(dry, wet, rate):
    hop = round(0.01 * rate)
    frames = math.ceil(len(dry) / hop)

    def energy(samples):
        mono = samples.mean(axis=1)
        x = np.pad(mono, (0, frames * hop - len(mono))).reshape(frames, hop)
        return np.mean(x * x, axis=1)

    floor = 0.0005**2
    a, b = energy(dry), energy(wet)
    a_smooth = ndimage.gaussian_filter1d(a, 5.0)
    b_smooth = ndimage.gaussian_filter1d(b, 5.0)
    db = np.clip(10 * np.log10((a_smooth + floor) / (b_smooth + floor)), -1.5, 2.6)
    activity = ndimage.gaussian_filter1d(
        np.clip(energy(wet - dry) / (0.05 * a + floor), 0, 1), 1.0
    )
    gains = 10 ** (db * activity / 20)
    return (
        wet
        * np.interp(np.arange(len(wet)), (np.arange(frames) + 0.5) * hop, gains)[
            :, None
        ]
    )


def _prevent_clipping(mix, delta, rate):
    # Lower the correction contribution alone near new overloads. Do not
    # normalize or limit the original guitar even on loud recordings.
    limit = np.maximum(0.9995, np.abs(mix))
    mask = np.abs(mix + delta) > limit
    if not mask.any():
        return delta, 0
    gains = np.ones_like(delta)
    gains[mask] = np.clip(
        (np.sign(delta[mask]) * limit[mask] - mix[mask]) / delta[mask], 0, 1
    )
    gains = gains.min(axis=1)
    guard = ndimage.minimum_filter1d(gains, max(3, round(rate * 0.006)))
    guard = np.minimum(
        gains, ndimage.gaussian_filter1d(guard, max(1, round(rate * 0.001)))
    )
    return delta * guard[:, None], int(np.count_nonzero(mask.any(axis=1)))


def process_audio(
    mix_path,
    vocal_path,
    score,
    output_dir,
    *,
    guitar_path=None,
    strength=1.0,
    ffmpeg="ffmpeg",
    ffprobe="ffprobe",
):
    """Write orig/tuned/guitar/mix FLOAT WAVs, returning measured score and report.

    For mixed input (guitar_path=None), mix + (tuned vocal - original vocal)
    retains the source outside edits. For independent stems, guitar is the
    unprocessed backing and the optional original media is only a video carrier.
    """
    if not np.isfinite(strength) or not 0 <= strength <= 1:
        raise ValueError("strength must be between zero and one")
    if not (mix_path or vocal_path or guitar_path):
        raise ValueError("An input performance is required")
    if guitar_path and not vocal_path:
        raise ValueError(
            "An independent guitar track also needs its matching vocal track"
        )
    if ffprobe == "ffprobe" and not shutil.which(ffprobe):
        sibling = Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix)
        if sibling.is_file():
            ffprobe = str(sibling)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    base, rate = _read(guitar_path or mix_path or vocal_path, ffmpeg, ffprobe)
    n = len(base)
    with tempfile.TemporaryDirectory(prefix="stems-") as temp:
        if not vocal_path:
            vocal_path = _separate(base, rate, Path(temp))
            mode = "demucs_residual"
        else:
            mode = (
                "independent"
                if guitar_path
                else ("supplied_vocal_residual" if mix_path else "dry")
            )
        if not mix_path and not guitar_path:
            orig = base
        else:
            orig = _read_aligned(vocal_path, rate, n, ffmpeg, ffprobe)
    if mode == "independent":
        guitar = base
        mix = guitar + orig
    elif mode == "dry":
        guitar = np.zeros_like(orig)
        mix = orig
    else:
        mix = base
        # A stereo learned vocal prediction from mono mixture must be folded
        # back to the real mono bus; the source format must not be expanded.
        if mix.shape[1] == 1 and orig.shape[1] > 1:
            orig = orig.mean(axis=1, keepdims=True)
        guitar = mix - orig
    data = copy.deepcopy(score)
    data["duration"] = n / rate
    entries = [
        (note, char)
        for phrase in data["phrases"]
        for char in phrase["chars"]
        for note in char["notes"]
    ]
    previous = 0.0
    for note, char in entries:
        a, b, hz = note["start"], note["end"], note["hz"]
        if (
            not np.isfinite([a, b, hz]).all()
            or a < previous - 0.001
            or a < 0
            or b <= a
            or b > data["duration"] + 0.002
            or hz < 25
            or hz > 1500
        ):
            raise ValueError(
                f"Invalid or overlapping timed melody at {char.get('char', '')}: {a}–{b}, {hz} Hz"
            )
        previous = b
    if not entries:
        raise ValueError("The score contains no timed notes")
    targets = [note["hz"] for note, _ in entries]
    low = max(38.0, min(65.0, min(targets) * 0.74))
    high = min(1400.0, max(740.0, max(targets) * 1.45))
    raw_pitch = _track(orig, rate, low, high)
    t = raw_pitch.times
    bleed = np.zeros(len(t), dtype=bool)
    whole_note_bleed = [False] * len(entries)
    working, refined_count = orig, 0
    if mode in ("demucs_residual", "supplied_vocal_residual"):
        bleed = backing_bleed_frames(
            orig, guitar, rate, t, raw_pitch.midi, raw_pitch.valid
        )
        eligible = []
        for index, (note, char) in enumerate(entries):
            start, end = note["start"], note["end"]
            voiced, _ = _segment(raw_pitch, start, end)
            whole_note_bleed[index] = _backing_dominates(bleed, voiced)
            if (
                strength > 0
                and not whole_note_bleed[index]
                and not note.get("keepOriginal")
                and not char.get("keepOriginal")
            ):
                eligible.append((start, end, voiced[~bleed[voiced]]))
        working, refined_count = refine_harmonics(
            orig, guitar, rate, raw_pitch, eligible, low, high
        )
        if refined_count:
            raw_pitch = _track(working, rate, low, high)
            bleed |= backing_bleed_frames(
                working, mix - working, rate, t, raw_pitch.midi, raw_pitch.valid
            )
    before = replace(raw_pitch, valid=raw_pitch.valid & ~bleed)
    hidden_pitch = bleed.copy()
    curve = np.zeros_like(t)
    ranges = []
    counts = {
        "corrected": 0,
        "already_on_target": 0,
        "insufficient_pitch": 0,
        "kept": 0,
        "large_leap": 0,
        "backing_bleed": 0,
    }
    for (note, char), protected in zip(entries, whole_note_bleed):
        start, end = note["start"], note["end"]
        hz = note["hz"]
        goal = 69 + 12 * math.log2(hz / 440)
        note["target"] = round(goal, 4)
        center = _estimate(before, note)
        originally_voiced, _ = _segment(raw_pitch, start, end)
        # Brief coincidences can occur when voice and accompaniment are in tune.
        # Require persistent agreement before leaving the whole note untouched.
        if char.get("keepOriginal") or note.get("keepOriginal") or strength == 0:
            status = "kept"
        elif protected or _backing_dominates(bleed, originally_voiced):
            status = "backing_bleed"
            a, b = np.searchsorted(t, [start, end])
            hidden_pitch[a:b] = True
        elif center is None:
            status = "insufficient_pitch"
        elif abs(goal - center) > 10:
            status = "large_leap"
        else:
            status = "corrected"
            a, b = np.searchsorted(t, [start, end])
            index = np.arange(a, b)
            reliable = index[before.valid[a:b]]
            local = np.interp(t[index], t[reliable], before.midi[reliable])
            # Smooth the slower within-note drift; retain fast vibrato and
            # natural attacks. Never infer a melody by snapping to a scale.
            local = ndimage.gaussian_filter1d(local, 4.0, mode="nearest")
            # Leave stable, in-tune notes untouched. Judge the slowly moving
            # centre so intentional vibrato need not be resynthesised.
            if (
                abs(goal - center) <= 0.12
                and np.percentile(np.abs(local - goal), 90) <= 0.25
            ):
                status = "already_on_target"
            else:
                offsets = goal - center + 0.85 * np.clip(center - local, -6.0, 6.0)
                curve[a:b] = strength * np.clip(offsets, -10.0, 10.0)
                ranges.append((start, end))
        note["correctionStatus"] = status
        counts[status] += 1
    curve = ndimage.gaussian_filter1d(curve, 1.5, mode="nearest")
    curve *= ndimage.gaussian_filter1d(
        ndimage.maximum_filter1d(before.valid.astype(float), 9), 1.5
    )
    wet = working.copy()
    details = {"voiced_groups": 0, "processed_groups": 0}
    if ranges and len(orig) / rate > 0.12 and np.any(np.abs(curve) >= 0.005):
        wet, details = shift_voice(working, rate, t, curve, low, high)
        wet = _match_level(working, wet, rate)
    weight = _sample_mask(n, rate, ranges)
    if bleed.any():
        # Preserve the original mix during leakage inside an otherwise editable
        # note. Interpolate between frame centres to avoid switching abruptly.
        weight *= np.interp(np.arange(n) / rate, t, (~bleed).astype(float))
    delta = (wet - working) * weight[:, None]
    # In independent mode a mono vocal can be centered in a stereo backing.
    delta, clipped = _prevent_clipping(mix, np.broadcast_to(delta, mix.shape), rate)
    if orig.shape[1] == 1 and delta.shape[1] > 1:
        delta = delta[:, :1]
    tuned = np.asarray(orig + delta, dtype=np.float32)
    result = np.asarray(mix + (tuned - orig), dtype=np.float32)
    # The moving voice supplies both pitch traces. Unassigned string energy in
    # the original vocal estimate stays audible, at its original pitch, in tuned.
    after = _track(working + delta if refined_count else tuned, rate, low, high)
    before.valid &= ~hidden_pitch
    after.valid &= ~hidden_pitch
    data["trace"], data["tunedTrace"] = before.trace(), after.trace()
    pre, post = [], []
    frame_pre, frame_post = [], []
    for note, _ in entries:
        start, end = note["start"], note["end"]
        shared, _ = _segment(before, start, end)
        shared = shared[after.valid[shared]]
        for track, key, diff_key in (
            (before, "observedHz", "delta"),
            (after, "tunedHz", "tunedDelta"),
        ):
            center = _display_pitch(track, note)
            note[key] = (
                None if center is None else round(440 * 2 ** ((center - 69) / 12), 2)
            )
            note[diff_key] = (
                None if center is None else round(center - note["target"], 3)
            )
        if note["delta"] is not None and note["tunedDelta"] is not None:
            pre.append(abs(note["delta"]) * 100)
            post.append(abs(note["tunedDelta"]) * 100)
            frame_pre.extend(np.abs(before.midi[shared] - note["target"]) * 100)
            frame_post.extend(np.abs(after.midi[shared] - note["target"]) * 100)
    for name, samples in (
        ("orig", orig),
        ("tuned", tuned),
        ("guitar", guitar),
        ("mix", result),
    ):
        sf.write(str(output / (name + ".wav")), samples, rate, subtype="FLOAT")

    def median(values):
        return round(float(np.median(values)), 2) if len(values) else None

    report = {
        "mode": mode,
        "duration": n / rate,
        "sampleRate": rate,
        "inputChannels": mix.shape[1],
        "strength": float(strength),
        "notes": len(entries),
        "noteStatus": counts,
        "harmonicRefinedNotes": refined_count,
        "measuredNotes": len(pre),
        "noteMedianAbsCentsBefore": median(pre),
        "noteMedianAbsCentsAfter": median(post),
        "pairedFrames": len(frame_pre),
        "frameMedianAbsCentsBefore": median(frame_pre),
        "frameMedianAbsCentsAfter": median(frame_post),
        "vocalLevelChangeDb": round(
            float(
                10
                * np.log10(
                    (np.mean(tuned * tuned) + 1e-12) / (np.mean(orig * orig) + 1e-12)
                )
            ),
            3,
        ),
        "outsideEditPeakDelta": float(
            np.abs(result[weight == 0] - mix[weight == 0]).max(initial=0)
        ),
        "mixPeak": float(np.abs(result).max()),
        "headroomLimitedSamples": clipped,
        "processedPulseGroups": details["processed_groups"],
    }
    return {"score": data, "report": report}
