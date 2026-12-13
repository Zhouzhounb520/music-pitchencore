import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from .score import import_musicxml, import_numbered, read_score, transpose, write_score


def binary(name, explicit=None):
    local = (
        Path(__file__).resolve().parents[2]
        / ".local-tools"
        / (name + ".exe" if os.name == "nt" else name)
    )
    configured = explicit or os.environ.get(name.upper())
    found = shutil.which(configured or name)
    if found:
        return str(Path(found).resolve())
    if not configured and local.is_file():
        return str(local)
    raise ValueError(
        f"缺少 {name}，请安装 FFmpeg（含 ffprobe），或设置 {name.upper()} 环境变量。"
    )


def video_stream(probe, path):
    command = [
        probe,
        "-v",
        "error",
        "-select_streams",
        "V:0",
        "-show_entries",
        "stream=index,codec_name",
        "-of",
        "json",
        str(path),
    ]
    return json.loads(subprocess.check_output(command))["streams"]


def mux(media, wav, out, ffmpeg, ffprobe):
    streams = video_stream(ffprobe, media)
    if not streams:
        return None
    base = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(media),
        "-i",
        str(wav),
        "-map",
        f"0:{streams[0]['index']}",
        "-map",
        "1:a:0",
        "-map_metadata",
        "0",
        "-c:a",
        "aac",
        "-b:a",
        "320k",
        "-movflags",
        "+faststart",
    ]
    attempt = subprocess.run(base + ["-c:v", "copy", str(out)], capture_output=True)
    if attempt.returncode:
        subprocess.run(
            base + ["-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", str(out)],
            check=True,
        )
        return "h264-reencoded"
    return "copied"


def render(args):
    from .engine import process_audio
    from .practice import export_practice
    from .compare import build_comparison

    ffmpeg, ffprobe = binary("ffmpeg", args.ffmpeg), binary("ffprobe", args.ffprobe)
    score = transpose(read_score(args.score), args.transpose)
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and not out.is_dir():
        raise ValueError("输出位置需要是目录")
    if (
        out.is_dir()
        and any(out.iterdir())
        and (not args.replace or not (out / ".guitar-practice-result").is_file())
    ):
        raise ValueError(
            "输出目录已有内容，请指定新目录。替换本程序的旧结果可用 --replace，旧版另存。"
        )
    for item in (args.media, args.vocal, args.guitar, args.mix_audio):
        if item and not Path(item).is_file():
            raise ValueError(f"找不到输入 {item}")
    if not (args.media or args.mix_audio or (args.vocal and args.guitar)):
        raise ValueError("请选择 --media，或提供 --vocal 和 --guitar 两根独立音轨")
    with tempfile.TemporaryDirectory(prefix=".guitar-job-", dir=out.parent) as temp:
        staged = Path(temp) / "result"
        tracks = staged / "tracks"
        tracks.mkdir(parents=True)
        print("1/3  分析人声、按谱修音并保留伴奏", flush=True)
        result = process_audio(
            args.mix_audio or args.media,
            args.vocal,
            score,
            tracks,
            guitar_path=args.guitar,
            strength=args.strength,
            ffmpeg=ffmpeg,
            ffprobe=ffprobe,
        )
        measured = result["score"]
        write_score(staged / "score.json", measured)
        print("2/3  封装修音版与原画面", flush=True)
        video = (
            mux(
                args.media,
                tracks / "mix.wav",
                staged / "corrected.mp4",
                ffmpeg,
                ffprobe,
            )
            if args.media
            else None
        )
        print("3/3  生成离线逐字练习页和逐句跟练视频", flush=True)
        export_practice(
            measured,
            tracks / "orig.wav",
            tracks / "tuned.wav",
            tracks / "guitar.wav",
            staged,
            ffmpeg=ffmpeg,
            font=args.font,
        )
        build_comparison(staged, measured, ffmpeg)
        report = result["report"]
        report["videoMode"] = video
        (staged / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        (staged / ".guitar-practice-result").write_text("0.1.0\n", encoding="ascii")
        backup = None
        if out.exists():
            if any(out.iterdir()):
                if not args.replace or not (out / ".guitar-practice-result").is_file():
                    raise ValueError("输出目录在处理期间已被占用")
                backup = out.with_name(out.name + ".previous-" + uuid.uuid4().hex[:8])
                out.rename(backup)
            else:
                out.rmdir()
        try:
            staged.rename(out)
        except OSError:
            if backup and not out.exists():
                backup.rename(out)
            raise
    print(f"完成：{out}")
    if backup:
        print(f"旧版：{backup}")


def serve(args):
    folder = Path(args.directory).resolve()
    if not (folder / "practice.html").is_file():
        raise ValueError("目录中找不到 practice.html")
    handler = partial(SimpleHTTPRequestHandler, directory=str(folder))
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/practice.html"
        print(url, flush=True)
        if args.open:
            import webbrowser

            webbrowser.open(url)
        server.serve_forever()


def parser():
    root = argparse.ArgumentParser(
        prog="music-pitchencore", description="天籁修音 · 本地人声修音与对照练习"
    )
    actions = root.add_subparsers(dest="action", required=True)
    actions.add_parser("studio", help="打开本地桌面界面")
    cmd = actions.add_parser("render", help="从弹唱、带时标词谱生成练习包")
    for name in ["media", "vocal", "guitar", "mix-audio", "font", "ffmpeg", "ffprobe"]:
        cmd.add_argument("--" + name)
    cmd.add_argument("--score", required=True)
    cmd.add_argument("--out", required=True)
    cmd.add_argument("--strength", type=float, default=0.93, help="0 到 1，默认 0.93")
    cmd.add_argument(
        "--transpose",
        type=float,
        default=0.0,
        help="按半音整体移调，允许小数，例如 -1.20",
    )
    cmd.add_argument("--replace", action="store_true")
    cmd = actions.add_parser("import-score", help="导入已展开、带歌词的单声部 MusicXML")
    cmd.add_argument("xml")
    cmd.add_argument("--out", required=True)
    cmd.add_argument("--part")
    cmd.add_argument("--bpm", type=float)
    cmd.add_argument("--offset", type=float, default=0.0)
    cmd.add_argument(
        "--tonic-hz", type=float, help="数字简谱的主音（Hz），不改变导入音符"
    )
    cmd = actions.add_parser("import-numbered", help="从手录的带字简谱 TSV 建立时间轴")
    cmd.add_argument("tsv")
    cmd.add_argument("--title")
    cmd.add_argument("--tonic-hz", type=float, required=True)
    cmd.add_argument("--out", required=True)
    cmd = actions.add_parser(
        "key-hint", help="从独立吉他 WAV 估计候选移调量，仅供试听确认"
    )
    cmd.add_argument("--guitar", required=True)
    cmd.add_argument("--score", required=True)
    cmd = actions.add_parser("demo", help="生成原创短示例及测试分轨")
    cmd.add_argument("--out", default="demo-out/input")
    cmd = actions.add_parser("serve", help="在 localhost 上打开练习页以录音")
    cmd.add_argument("directory")
    cmd.add_argument("--port", type=int, default=0)
    cmd.add_argument("--open", action="store_true")
    cmd = actions.add_parser("edit", help="在本地浏览器试听并校准词谱")
    cmd.add_argument("--score", required=True)
    cmd.add_argument("--media", required=True)
    cmd.add_argument("--out", required=True)
    cmd.add_argument("--port", type=int, default=0)
    cmd.add_argument("--no-open", action="store_true")
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action == "studio":
            from .studio import launch

            launch()
        elif args.action == "render":
            render(args)
        elif args.action == "serve":
            serve(args)
        elif args.action == "edit":
            from .editor import edit

            edit(args)
        elif args.action == "demo":
            from .demo import make_demo

            print(make_demo(args.out).resolve())
        elif args.action == "key-hint":
            from .hints import guitar_hint

            print(
                json.dumps(
                    guitar_hint(args.guitar, read_score(args.score)["tonicHz"]),
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif args.action == "import-numbered":
            write_score(args.out, import_numbered(args.tsv, args.title, args.tonic_hz))
        else:
            result = import_musicxml(
                args.xml,
                part_id=args.part,
                bpm=args.bpm,
                offset=args.offset,
                tonic=args.tonic_hz,
            )
            write_score(args.out, result)
            print(Path(args.out).resolve())
        return 0
    except KeyboardInterrupt:
        return 130
    except (
        ValueError,
        OSError,
        KeyError,
        ParseError,
        BadZipFile,
        subprocess.SubprocessError,
        RuntimeError,
    ) as exc:
        print(f"运行失败：{exc}", file=sys.stderr)
        return 1
