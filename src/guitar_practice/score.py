"""Portable, monophonic, concert-pitch score on a performance timeline."""

import bisect
import copy
import json
import math
import statistics
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


def midi_to_hz(midi):
    return 440 * 2 ** ((midi - 69) / 12)


def pitch_fields(hz, tonic):
    midi = 69 + 12 * math.log2(hz / 440)
    index = round(midi)
    octave, step = divmod(round(12 * math.log2(hz / tonic)), 12)
    names = ("C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B")
    degrees = ("1", "♯1", "2", "♭3", "3", "4", "♯4", "5", "♭6", "6", "♭7", "7")
    label = ("低" * -octave if octave < 0 else "高" * octave) + degrees[step]
    return dict(
        hz=round(hz, 5),
        target=round(midi, 5),
        name=f"{names[index % 12]}{index // 12 - 1}",
        degree=label,
    )


def number(value, label):
    try:
        n = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{label} 必须是数字") from exc
    if not math.isfinite(n):
        raise ValueError(f"{label} 必须有限")
    return n


def validate(score):
    if not isinstance(score, dict) or score.get("schemaVersion", 1) != 1:
        raise ValueError("需要 schemaVersion=1 的乐谱对象")
    if not isinstance(score.get("title"), str) or not score["title"].strip():
        raise ValueError("乐谱缺少标题 title")
    tonic = number(score.get("tonicHz"), "tonicHz")
    if not 20 <= tonic <= 3000:
        raise ValueError("tonicHz 须为实际主音频率（Hz）")
    if not isinstance(score.get("phrases"), list) or not score["phrases"]:
        raise ValueError("乐谱中没有乐句")
    last_end = 0.0
    for pi, phrase in enumerate(score["phrases"], 1):
        if (
            not isinstance(phrase, dict)
            or not isinstance(phrase.get("chars"), list)
            or not phrase["chars"]
        ):
            raise ValueError(f"第 {pi} 句没有歌词")
        chars = phrase["chars"]
        for ci, char in enumerate(chars, 1):
            where = f"第 {pi} 句第 {ci} 字"
            if (
                not isinstance(char, dict)
                or not isinstance(char.get("char"), str)
                or not char["char"].strip()
                or not char.get("notes")
            ):
                raise ValueError(f"{where} 缺歌词或目标音")
            for note in char["notes"]:
                start, end, hz = (
                    number(note.get(k), where + " " + k) for k in ("start", "end", "hz")
                )
                if (
                    start < 0
                    or start < last_end - 0.00011
                    or end <= start
                    or not 30 <= hz <= 2400
                ):
                    raise ValueError(
                        f"{where} 的音高或时界无效（需要单声部不重叠的音）"
                    )
                last_end = end
                for k, v in pitch_fields(hz, tonic).items():
                    note.setdefault(k, v)
                note.update(start=start, end=end, hz=hz)
            char["start"], char["end"] = (
                char["notes"][0]["start"],
                char["notes"][-1]["end"],
            )
            for field, default in [("audioStart", "start"), ("audioEnd", "end")]:
                char[field] = number(
                    char.get(field, char[default]), where + " " + field
                )
            if char["audioStart"] < 0 or char["audioEnd"] <= char["audioStart"]:
                raise ValueError(f"{where} 的实际发音区间无效")
        phrase["text"] = "".join(c["char"] for c in chars)
        phrase["start"] = min(
            c["audioStart"] if c["audioStart"] < c["start"] else c["start"]
            for c in chars
        )
        phrase["end"] = max(max(c["end"], c["audioEnd"]) for c in chars)
    min_length = max(p["end"] for p in score["phrases"])
    score["duration"] = number(score.get("duration", min_length), "duration")
    if score["duration"] < min_length - 0.001:
        raise ValueError("乐谱时长短于最后一个字")
    score.update(schemaVersion=1, tonicHz=tonic)
    return score


def transpose(score, semitones):
    s = copy.deepcopy(score)
    if semitones:
        factor = 2 ** (number(semitones, "移调量") / 12)
        s["tonicHz"] *= factor
        for p in s["phrases"]:
            for c in p["chars"]:
                for n in c["notes"]:
                    n.update(pitch_fields(n["hz"] * factor, s["tonicHz"]))
    return validate(s)


def read_score(path):
    return validate(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def write_score(path, score):
    Path(path).write_text(
        json.dumps(score, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def import_numbered(path, title, tonic):
    """One sung note per tab-separated row. A tilde continues the previous lyric."""
    import csv
    import re

    groups = []
    chars = []
    prev = None
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        fields = {"phrase", "lyric", "start", "end", "degree"}
        if not fields.issubset(reader.fieldnames or []):
            raise ValueError(
                "TSV 表头应为 phrase, lyric, start, end, degree（Tab 分隔）"
            )
        for i, row in enumerate(reader, 2):
            phrase = row["phrase"].strip()
            lyric = row["lyric"].strip()
            token = row["degree"].strip()
            if not phrase:
                raise ValueError(f"第 {i} 行缺乐句编号")
            if phrase != prev:
                chars = []
                groups.append({"chars": chars})
                prev = phrase
            if lyric != "~":
                chars.append({"char": lyric, "notes": []})
            if not chars:
                raise ValueError(f"第 {i} 行没有可延续的字")
            m = re.fullmatch(r"(低*|高*)([#♯b♭]?)([1-7])", token)
            if not m:
                raise ValueError(f"第 {i} 行的简谱音级无效：{token}")
            octave = m[1].count("高") - m[1].count("低")
            steps = (
                (0, 2, 4, 5, 7, 9, 11)[int(m[3]) - 1]
                + octave * 12
                + {"#": 1, "♯": 1, "b": -1, "♭": -1, "": 0}[m[2]]
            )
            fields_pitch = pitch_fields(tonic * 2 ** (steps / 12), tonic)
            chars[-1]["notes"].append(
                dict(
                    start=number(row["start"], "start"),
                    end=number(row["end"], "end"),
                    **fields_pitch,
                )
            )
    return validate(
        dict(
            schemaVersion=1,
            title=title or Path(path).stem,
            tonicHz=tonic,
            phrases=groups,
        )
    )


def xml_root(path):
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as book:
            rootfile = ET.fromstring(book.read("META-INF/container.xml")).find(
                ".//{*}rootfile"
            )
            if rootfile is None:
                raise ValueError("MXL 中没有乐谱文件")
            data = book.read(rootfile.attrib["full-path"])
    else:
        data = Path(path).read_bytes()
    root = ET.fromstring(data)
    for elem in root.iter():
        elem.tag = elem.tag.rsplit("}", 1)[-1]
    if root.tag != "score-partwise":
        raise ValueError("支持 MusicXML score-partwise 格式")
    return root


def import_musicxml(path, *, part_id=None, bpm=None, offset=0.0, tonic=None):
    """Import an unfolded monophonic vocal part. Times can be retimed in the editor."""
    root = xml_root(path)
    parts = root.findall("part")
    matches = [p for p in parts if p.get("id") == part_id] if part_id else parts
    if len(matches) != 1:
        ids = ", ".join(p.get("id", "?") for p in parts)
        raise ValueError(f"请用 --part 指定带词单声部，候选 {ids}")
    part = matches[0]
    if part.find(".//repeat") is not None or any(
        any(k in s.attrib for k in ("dacapo", "dalsegno", "tocoda"))
        for s in part.iter("sound")
    ):
        raise ValueError("请先在制谱软件展开反复和跳转，再导出实际演唱顺序")
    tempo = [(0.0, 120.0)]
    divisions, pos, chromatic = 1, 0.0, 0
    groups = []
    current = []
    active = None
    last_note = None
    key_pc = None
    prev_rest = 0.0
    for measure in part.findall("measure"):
        for el in measure:
            if el.tag == "attributes":
                divisions = int(el.findtext("divisions", str(divisions)))
                if divisions <= 0:
                    raise ValueError("MusicXML divisions 无效")
                key = el.find("key")
                if key is not None and key_pc is None:
                    key_pc = (
                        7 * int(key.findtext("fifths", "0"))
                        + (9 if key.findtext("mode") == "minor" else 0)
                    ) % 12
                tr = el.find("transpose")
                if tr is not None:
                    chromatic = float(tr.findtext("chromatic", "0")) + 12 * int(
                        tr.findtext("octave-change", "0")
                    )
            elif el.tag in ("direction", "sound"):
                sound = el if el.tag == "sound" else el.find("sound")
                met = el.find(".//metronome")
                speed = None
                if sound is not None and "tempo" in sound.attrib:
                    speed = float(sound.get("tempo"))
                elif met is not None and met.findtext("per-minute"):
                    unit = {
                        "whole": 4,
                        "half": 2,
                        "quarter": 1,
                        "eighth": 0.5,
                        "16th": 0.25,
                    }.get(met.findtext("beat-unit"))
                    if unit is None:
                        raise ValueError("不支持此节拍单位，请指定展开后的四分音符速度")
                    dots = len(met.findall("beat-unit-dot"))
                    speed = (
                        float(met.findtext("per-minute")) * unit * (2 - 2 ** (-dots))
                    )
                if speed is not None:
                    beat = pos + float(el.findtext("offset", "0")) / divisions
                    tempo.append((max(0.0, beat), speed))
            elif el.tag == "backup" or (
                el.tag == "note" and el.find("chord") is not None
            ):
                raise ValueError("所选声部同时含多个音，请导出单声部人声旋律")
            elif el.tag == "forward":
                pos += float(el.findtext("duration", "0")) / divisions
                active = None
                last_note = None
            elif el.tag == "note":
                if el.find("grace") is not None:
                    raise ValueError("请先将倚音写成有时值的音符，以便对齐转音")
                length = float(el.findtext("duration", "0")) / divisions
                if length <= 0:
                    raise ValueError("MusicXML 存在零时长音符")
                end = pos + length
                if el.find("rest") is not None:
                    prev_rest += length
                    active = None
                    last_note = None
                    pos = end
                    continue
                pitch = el.find("pitch")
                if pitch is None:
                    raise ValueError("所选声部包含无固定音高音符")
                step = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[
                    pitch.findtext("step")
                ]
                midi = (
                    12 * (int(pitch.findtext("octave")) + 1)
                    + step
                    + float(pitch.findtext("alter", "0"))
                    + chromatic
                )
                lyrics = el.findall("lyric")
                lyric = next(
                    (x for x in lyrics if x.get("number", "1") == "1"),
                    lyrics[0] if lyrics else None,
                )
                word = (
                    "".join(t.text or "" for t in lyric.findall("text")).strip()
                    if lyric is not None
                    else ""
                )
                tied = any(
                    t.get("type") == "stop"
                    for t in el.findall("tie") + el.findall("notations/tied")
                )
                if (
                    tied
                    and not word
                    and last_note is not None
                    and last_note["midi"] == midi
                ):
                    last_note["end"] = end
                else:
                    if word or active is None:
                        if current and (prev_rest >= 0.5 or len(current) >= 12):
                            groups.append(current)
                            current = []
                        if not word:
                            raise ValueError("所选声部缺歌词，请补词或使用带时标 JSON")
                        active = {"char": word, "notes": []}
                        current.append(active)
                    last_note = {"start": pos, "end": end, "midi": midi}
                    active["notes"].append(last_note)
                prev_rest = 0.0
                pos = end
    if current:
        groups.append(current)
    if not groups:
        raise ValueError("乐谱没有带词旋律")
    if bpm is not None:
        tempo = [(0.0, number(bpm, "BPM"))]
    changes = sorted(dict(tempo).items())
    if any(v <= 0 or not math.isfinite(v) for _, v in changes):
        raise ValueError("BPM 必须大于零")
    beats = [k for k, _ in changes]
    secs = [float(offset)]
    for i in range(1, len(beats)):
        secs.append(secs[-1] + (beats[i] - beats[i - 1]) * 60 / changes[i - 1][1])

    def seconds(q):
        i = bisect.bisect_right(beats, q) - 1
        return round(secs[i] + (q - beats[i]) * 60 / changes[i][1], 6)

    midis = [n["midi"] for group in groups for c in group for n in c["notes"]]
    pc = key_pc or 0
    tonic = tonic or midi_to_hz(pc + 12 * round((statistics.median(midis) - pc) / 12))
    for group in groups:
        for char in group:
            for note in char["notes"]:
                note.update(
                    start=seconds(note["start"]),
                    end=seconds(note["end"]),
                    **pitch_fields(midi_to_hz(note.pop("midi")), tonic),
                )
    return validate(
        dict(
            schemaVersion=1,
            title=root.findtext("./work/work-title")
            or root.findtext("movement-title")
            or Path(path).stem,
            tonicHz=tonic,
            duration=seconds(pos),
            phrases=[{"chars": g} for g in groups],
        )
    )
