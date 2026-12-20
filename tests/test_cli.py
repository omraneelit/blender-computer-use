import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from bcu import cli

ROOT = Path(__file__).resolve().parents[1]


class CLITest(unittest.TestCase):
    def test_empty_mode_uses_desktop_and_keeps_x11_display(self):
        with patch.dict(os.environ, {
            "BCU_MODE": "", "DISPLAY": ":7", "WAYLAND_DISPLAY": "wayland-0",
            "WAYLAND_SOCKET": "3",
        }, clear=True), patch.object(cli, "_serve") as serve:
            cli.main()
            self.assertEqual(os.environ["BCU_MODE"], "desktop")
            self.assertEqual(os.environ["DISPLAY"], ":7")
            self.assertNotIn("WAYLAND_DISPLAY", os.environ)
            self.assertNotIn("WAYLAND_SOCKET", os.environ)
        serve.assert_called_once_with()

    def test_virtual_mode_reports_missing_xvfb_on_stderr(self):
        result = subprocess.run(
            [sys.executable, "-m", "bcu.cli"],
            cwd=ROOT,
            env={**os.environ, "BCU_MODE": "virtual", "PATH": ""},
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("Virtual mode requires xvfb-run", result.stderr)
