"""Run an unattended encoder, probe, or separator with explicit I/O."""

import subprocess
from pathlib import Path


def run_tool(args, *, input_data=None, check=True):
    result = subprocess.run(
        args,
        input=input_data,
        stdin=subprocess.DEVNULL if input_data is None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # Windowless GUI parents on Windows do not guarantee windowless children.
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    tool = Path(args[0]).name
    if (result.returncode & 0xFFFFFFFF) == 0xC000013A:
        raise RuntimeError(f"{tool} 被 Windows 中断（0xC000013A），生成未完成。")
    if check and result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()[-3500:]
        message = f"{tool} 运行失败（退出码 {result.returncode}）"
        raise RuntimeError(f"{message}：{detail}" if detail else message)
    return result
