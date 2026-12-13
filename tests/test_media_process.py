import subprocess
import sys
import unittest
from unittest.mock import patch

from guitar_practice.media_process import run_tool


class MediaProcessTest(unittest.TestCase):
    def test_noninteractive_tool_has_no_console_window_or_inherited_input(self):
        command = ["ffprobe", "-version"]
        success = subprocess.CompletedProcess(command, 0, b"version", b"")
        with patch("subprocess.run", return_value=success) as invoke:
            self.assertIs(run_tool(command), success)
        options = invoke.call_args.kwargs
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(
            options.get("creationflags", 0), getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )

    def test_binary_input_reaches_child_unchanged(self):
        command = [
            sys.executable,
            "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())",
        ]
        pcm = bytes(range(256)) * 257
        self.assertEqual(run_tool(command, input_data=pcm).stdout, pcm)

    def test_regular_failure_reports_stderr_and_can_be_inspected(self):
        command = [
            sys.executable,
            "-c",
            "import sys; sys.stderr.write('encoder diagnostic'); sys.exit(7)",
        ]
        with self.assertRaisesRegex(RuntimeError, "encoder diagnostic"):
            run_tool(command)
        result = run_tool(command, check=False)
        self.assertEqual(result.returncode, 7)
        self.assertIn(b"encoder diagnostic", result.stderr)

    def test_console_interruption_is_not_treated_as_a_codec_failure(self):
        command = ["ffmpeg", "-i", "private-source-name.mp4"]
        stopped = subprocess.CompletedProcess(command, 0xC000013A, b"", b"")
        with patch("subprocess.run", return_value=stopped):
            for check in (True, False):
                with self.subTest(check=check):
                    with self.assertRaisesRegex(
                        RuntimeError, "中断|终止|取消"
                    ) as error:
                        run_tool(command, check=check)
                    self.assertNotIn("private-source-name.mp4", str(error.exception))
