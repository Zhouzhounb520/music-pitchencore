"""Build a self-contained browser lesson and a captioned three-pass practice film."""

from __future__ import annotations

import base64
import copy
import html
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from PIL import Image, ImageDraw, ImageFont
from scipy.signal import resample_poly


RATE = 24000
FPS = 25
STAGES = ("目标旋律", "你的原唱", "修音示范")
INK = "#213833"
MUTED = "#546561"
COLORS = ("#24594b", "#79553e", "#385a84")
HERE = Path(__file__).parent


def _mono(path):
    audio, rate = sf.read(path, always_2d=True, dtype="float32")
    mono = audio.mean(axis=1)
    if audio.shape[1] > 1:
        # Opposite-polarity stereo recordings can cancel in a naive downmix.
        loudest = int(np.argmax(np.mean(audio**2, axis=0)))
        channel = audio[:, loudest]
        if np.mean(mono**2) < 0.09 * np.mean(channel**2):
            mono = channel
    if rate == RATE:
        return mono
    divisor = math.gcd(rate, RATE)
    return resample_poly(mono, RATE // divisor, rate // divisor).astype("float32")


def _prepare(score):
    data = copy.deepcopy(score)
    data.setdefault("title", "弹唱练习")
    data.setdefault("trace", [])
    data.setdefault("tunedTrace", [])
    for phrase in data["phrases"]:
        chars = phrase["chars"]
        phrase.setdefault("text", "".join(c["char"] for c in chars))
        for char in chars:
            char.setdefault("start", char["notes"][0]["start"])
            char.setdefault("end", char["notes"][-1]["end"])
            char.setdefault("audioStart", char["start"])
            char.setdefault("audioEnd", char["end"])
            for n in char["notes"]:
                n.setdefault("target", 69 + 12 * math.log2(n["hz"] / 440))
                midi = round(n["target"])
                names = (
                    "C",
                    "C♯",
                    "D",
                    "E♭",
                    "E",
                    "F",
                    "F♯",
                    "G",
                    "A♭",
                    "A",
                    "B♭",
                    "B",
                )
                n.setdefault("name", f"{names[midi % 12]}{midi // 12 - 1}")
                n.setdefault("degree", n["name"])
                n.setdefault("observedHz", None)
                n.setdefault("delta", None)
            char.setdefault("comment", "")
        phrase.setdefault("start", min(chars[0]["audioStart"], chars[0]["start"]))
        phrase.setdefault("end", max(chars[-1]["audioEnd"], chars[-1]["end"]))
    return data


def _reference(data, length):
    ref = np.zeros(length, dtype="float32")
    for phrase in data["phrases"]:
        for char in phrase["chars"]:
            phase = 0.0
            for n in char["notes"]:
                a = round(RATE * n["start"])
                b = min(length, round(RATE * n["end"]))
                if a < 0 or b <= a:
                    raise ValueError(f"Empty or out-of-bounds note on {char['char']!r}")
                pos = np.arange(b - a)
                angles = phase + pos * (2 * np.pi * n["hz"] / RATE)
                phase = float(
                    (phase + (b - a) * 2 * np.pi * n["hz"] / RATE) % (2 * np.pi)
                )
                # Slight attacks between notes preserve the transitions in a melisma.
                envelope = np.minimum(
                    1.0,
                    np.minimum(pos, b - a - 1 - pos) / max(1, min(100, (b - a) // 4)),
                )
                ref[a:b] = (
                    0.15
                    * envelope
                    * (
                        np.sin(angles)
                        + 0.32 * np.sin(2 * angles)
                        + 0.12 * np.sin(3 * angles)
                    )
                )
    return ref


def _level(tracks):
    """Use identical gain for both human takes. Playback gain never changes stems."""
    orig, tuned = tracks["orig"], tracks["tuned"]
    voiced = np.abs(orig) > 0.0075
    if voiced.any():
        rms = math.sqrt(np.mean(orig[voiced] ** 2))
        peak = max(float(np.abs(orig).max()), float(np.abs(tuned).max()), 0.01)
        gain = min(0.115 / rms, 0.92 / peak, 4.0)
        tracks["orig"] = orig * gain
        tracks["tuned"] = tuned * gain


def _embedded_audio(tracks, folder, ffmpeg):
    result = {}
    for key, signal in tracks.items():
        target = folder / f"{key}.mp3"
        subprocess.run(
            [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-f",
                "f32le",
                "-ar",
                str(RATE),
                "-ac",
                "1",
                "-i",
                "pipe:0",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "96k",
                "-write_xing",
                "1",
                str(target),
            ],
            input=signal.astype("<f4").tobytes(),
            check=True,
        )
        result[key] = base64.b64encode(target.read_bytes()).decode("ascii")
    return result


def _font_path(custom):
    if custom:
        if not Path(custom).is_file():
            raise ValueError(f"Cannot open caption font: {custom}")
        return str(custom)
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    candidates = [
        windows / "msyh.ttc",
        windows / "simhei.ttf",
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Medium.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
    ]
    for font in candidates:
        if font.is_file():
            return str(font)
    raise ValueError(
        "Install a CJK font (for example Noto Sans CJK) or supply --font PATH."
    )


class Captions:
    """Draw the active syllable and note; each page accommodates up to twelve syllables."""

    def __init__(self, data, font):
        self.data = data
        self.font = font
        self.fonts = {}

    def label(self, draw, x, y, text, size, color=INK, anchor="lm", limit=None):
        text = str(text)
        while True:
            if size not in self.fonts:
                self.fonts[size] = ImageFont.truetype(self.font, size)
            f = self.fonts[size]
            if limit is None or draw.textlength(text, font=f) <= limit or size <= 10:
                break
            size -= 1
        draw.text((x, y), text, fill=color, font=f, anchor=anchor)

    def image(self, pi, stage, active, note):
        im = Image.new("RGB", (720, 870), "#f8f5ee")
        d = ImageDraw.Draw(im)
        phrase = self.data["phrases"][pi]
        chars = phrase["chars"]
        color = COLORS[stage]
        self.label(d, 46, 68, self.data["title"], 44, limit=625)
        d.line((46, 120, 674, 120), fill="#a8b8ad", width=2)
        for i, name in enumerate(STAGES):
            x = 47 + 212 * i
            d.rounded_rectangle(
                (x, 155, x + 201, 213),
                radius=12,
                fill=color if i == stage else "#e9e7df",
            )
            self.label(
                d, x + 100, 183, name, 25, "white" if i == stage else MUTED, "mm"
            )
        self.label(d, 46, 274, f"第 {pi + 1} 句", 28, color)
        self.label(
            d, 674, 274, f"{pi + 1} / {len(self.data['phrases'])}", 23, MUTED, "rm"
        )
        start = max(0, active) // 12 * 12
        visible = chars[start : start + 12]
        rows = 1 if len(visible) <= 6 else 2
        columns = math.ceil(len(visible) / rows)
        for row in range(rows):
            group = visible[row * columns : (row + 1) * columns]
            widths = np.array(
                [max(84.0, min(180.0, 24 + 26 * len(c["notes"]))) for c in group]
            )
            widths *= min(1.0, 630 / sum(widths))
            left = (720 - sum(widths)) / 2
            cy = 460 + (row - (rows - 1) / 2) * 138
            for j, (char, cell) in enumerate(zip(group, widths)):
                selected = start + row * columns + j == active
                cx = left + cell / 2
                left += cell
                if selected:
                    d.rounded_rectangle(
                        (cx - cell * 0.46, cy - 51, cx + cell * 0.46, cy + 51),
                        radius=12,
                        fill=color,
                    )
                self.label(
                    d,
                    cx,
                    cy - 18,
                    char["char"],
                    36,
                    "white" if selected else INK,
                    "mm",
                    cell * 0.85,
                )
                notes = char["notes"]
                # Center a moving window on long melismas.
                first = min(max(note - 2, 0), max(0, len(notes) - 5)) if selected else 0
                window = notes[first : first + 5]
                step = min(30, (cell - 8) / len(window))
                for m, n in enumerate(window):
                    x = cx + (m - (len(window) - 1) / 2) * step
                    self.label(
                        d,
                        x,
                        cy + 23,
                        n["degree"],
                        21,
                        "white" if selected else MUTED,
                        "mm",
                        step - 1,
                    )
                    if selected and first + m == note:
                        d.line(
                            (x - 6, cy + 42, x + 6, cy + 42), fill="#ffe1a3", width=3
                        )
        d.line((46, 656, 674, 656), fill="#c8cfc5", width=2)
        tonic = self.data.get("tonicHz")
        if tonic:
            self.label(d, 46, 718, f"本次定调    1 = {tonic:.1f} Hz", 24, MUTED)
        self.label(d, 46, 775, "原片位置", 23, MUTED)
        self.label(
            d,
            674,
            775,
            f"{phrase['start']:.1f} – {phrase['end']:.1f} 秒",
            23,
            INK,
            "rm",
        )
        d.rectangle((46, 825, 674, 830), fill="#d8dfd6")
        fraction = (pi + (stage + (max(0, active) + 0.5) / len(chars)) / 3) / len(
            self.data["phrases"]
        )
        d.rectangle((46, 825, 46 + max(2, 628 * fraction), 830), fill=color)
        return im


def _make_video(data, tracks, folder, output, ffmpeg, font):
    captions = Captions(data, font)
    timeline = []
    samples = []
    sample_count = frame_count = 0
    images = {}

    def append(block, key):
        nonlocal sample_count, frame_count
        if not len(block):
            return
        samples.append(block)
        sample_count += len(block)
        next_frame = round(sample_count * FPS / RATE)
        if next_frame <= frame_count:
            return
        if key not in images:
            name = f"f{len(images):05d}.png"
            captions.image(*key).save(folder / name, compress_level=2)
            images[key] = name
        timeline.extend([images[key]] * (next_frame - frame_count))
        frame_count = next_frame

    for pi, ph in enumerate(data["phrases"]):
        chars = ph["chars"]
        for stage, track_name in enumerate(("ref", "orig", "tuned")):
            track = tracks[track_name]
            key = (pi, stage, -1, -1)
            append(np.zeros(round(0.4 * RATE), np.float32), key)
            a = round(RATE * chars[0]["start" if stage == 0 else "audioStart"])
            b = round(RATE * chars[-1]["end" if stage == 0 else "audioEnd"])
            clip = track[a:b].copy()
            if not len(clip):
                raise ValueError(f"Empty practice phrase: {ph['text']}")
            fade = min(100, len(clip) // 2)
            if fade:
                fade_in = np.linspace(0, 1, fade, dtype="float32")
                clip[:fade] *= fade_in
                clip[-fade:] *= fade_in[::-1]
            cursor = 0
            for ci, c in enumerate(chars):
                for ni, n in enumerate(c["notes"]):
                    start = c["audioStart"] if stage and ni == 0 else n["start"]
                    end = (
                        c["audioEnd"]
                        if stage and ni == len(c["notes"]) - 1
                        else n["end"]
                    )
                    begin = min(len(clip), max(cursor, round(start * RATE) - a))
                    finish = min(len(clip), max(begin, round(end * RATE) - a))
                    append(clip[cursor:begin], key)
                    append(clip[begin:finish], (pi, stage, ci, ni))
                    cursor = finish
            append(clip[cursor:], key)
            append(
                np.zeros(round((0.48 if stage == 2 else 0.22) * RATE), np.float32), key
            )
    audio = folder / "stages.wav"
    sf.write(audio, np.concatenate(samples), RATE, subtype="PCM_16")
    manifest = folder / "caption.ffconcat"
    manifest.write_text(
        "ffconcat version 1.0\n"
        + "".join(f"file '{n}'\nduration 0.04\n" for n in timeline),
        encoding="ascii",
    )
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            str(manifest),
            "-i",
            str(audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-threads",
            "4",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )


def export_practice(
    score: dict,
    original_vocal: Path,
    tuned_vocal: Path,
    guitar: Path,
    output_dir: Path,
    *,
    ffmpeg: str = "ffmpeg",
    font: str | None = None,
):
    """Write reference.wav, practice.html and practice.mp4 from an aligned score."""
    output_dir = Path(output_dir)
    output_dir.mkdir(exist_ok=True, parents=True)
    chosen_font = _font_path(font)
    data = _prepare(score)
    tracks = {
        k: _mono(p)
        for k, p in (
            ("orig", original_vocal),
            ("tuned", tuned_vocal),
            ("guitar", guitar),
        )
    }
    if max(map(len, tracks.values())) - min(map(len, tracks.values())) > 4:
        raise ValueError(
            "Practice audio stems must share the source timeline and duration."
        )
    tracks["ref"] = _reference(data, len(tracks["orig"]))
    _level(tracks)
    page, video = output_dir / "practice.html", output_dir / "practice.mp4"
    with tempfile.TemporaryDirectory(prefix=".practice-", dir=output_dir) as scratch:
        folder = Path(scratch)
        sf.write(folder / "reference.wav", tracks["ref"], RATE, subtype="PCM_16")
        media = _embedded_audio(tracks, folder, ffmpeg)
        serialized = json.dumps(
            data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        replacements = {
            "@@TITLE@@": html.escape(str(data["title"])),
            "@@DATA@@": serialized.replace("<", "\\u003c"),
            "@@SOUNDS@@": json.dumps(media, separators=(",", ":")),
            "@@SCRIPT@@": (HERE / "player.js").read_text(encoding="utf-8"),
        }
        document = re.sub(
            r"@@(?:TITLE|DATA|SOUNDS|SCRIPT)@@",
            lambda match: replacements[match[0]],
            (HERE / "player.html").read_text(encoding="utf-8"),
        )
        (folder / page.name).write_text(document, encoding="utf-8")
        _make_video(data, tracks, folder, folder / video.name, ffmpeg, chosen_font)
        for name in ("reference.wav", page.name, video.name):
            (folder / name).replace(output_dir / name)
    return page, video
