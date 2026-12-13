"""Loopback-only score editor. The browser sees exactly the selected recording."""

import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import tempfile
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .score import read_score, validate, write_score


def edit(args):
    initial = read_score(args.score)
    media = Path(args.media).resolve()
    dest = Path(args.out).resolve()
    if not media.is_file():
        raise ValueError("找不到试听媒体")
    if dest == media:
        raise ValueError("校准结果不能覆盖音视频")
    editor = Path(__file__).with_name("editor.html").read_text(encoding="utf-8")
    token = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def body(self, code, mime, data):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/":
                self.body(
                    200,
                    "text/html; charset=utf-8",
                    editor.replace("__SAVE_TOKEN__", token).encode(),
                )
            elif self.path == "/score":
                self.body(
                    200,
                    "application/json",
                    json.dumps(initial, ensure_ascii=False).encode(),
                )
            elif self.path == "/media":
                size = media.stat().st_size
                start, end = 0, size - 1
                requested = self.headers.get("Range")
                if requested:
                    match = re.fullmatch(r"bytes=(\d+)-(\d*)", requested)
                    if not match:
                        self.send_error(416)
                        return
                    start = int(match[1])
                    end = min(int(match[2]), end) if match[2] else end
                    if start > end:
                        self.send_error(416)
                        return
                self.send_response(206 if requested else 200)
                self.send_header(
                    "Content-Type",
                    mimetypes.guess_type(str(media))[0] or "application/octet-stream",
                )
                self.send_header("Accept-Ranges", "bytes")
                if requested:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                with media.open("rb") as stream:
                    stream.seek(start)
                    remaining = end - start + 1
                    try:
                        while remaining:
                            chunk = stream.read(min(1 << 16, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
            else:
                self.send_error(404)

        def do_POST(self):
            nonlocal initial
            if self.path != "/save" or self.headers.get("X-Editor-Token") != token:
                self.send_error(403)
                return
            try:
                length = int(self.headers["Content-Length"])
                if not 0 < length <= 32 * 1024**2:
                    raise ValueError("乐谱大小无效")
                edited = validate(json.loads(self.rfile.read(length)))
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as temp:
                    tmp = Path(temp.name)
                try:
                    write_score(tmp, edited)
                    os.replace(tmp, dest)
                finally:
                    tmp.unlink(missing_ok=True)
                initial = edited
                self.body(200, "text/plain; charset=utf-8", str(dest).encode())
            except (ValueError, KeyError, TypeError, OSError) as e:
                self.body(400, "text/plain; charset=utf-8", str(e).encode())

    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if not args.no_open:
            webbrowser.open(url)
        server.serve_forever()
