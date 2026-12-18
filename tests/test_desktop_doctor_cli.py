"""Tests for desktop integration, doctor diagnostics, and CLI subcommands."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from o365_wine.cli import main
from o365_wine.config import Config
from o365_wine.desktop import install_desktop_entries, uninstall_desktop_entries
from o365_wine.doctor import run_doctor


class TestDesktopDoctorCli(unittest.TestCase):
    def test_desktop_install_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            apps_dir = base / "applications"
            icons_dir = base / "icons"
            bin_dir = base / "bin"

            res = install_desktop_entries(
                cli_bin="/home/user/.local/bin/o365-wine",
                set_defaults=False,
                apps_dir=apps_dir,
                icons_dir=icons_dir,
                bin_dir=bin_dir,
            )
            self.assertEqual(len(res["desktop"]), 4)
            self.assertEqual(len(res["icons"]), 4)
            self.assertEqual(len(res["shims"]), 4)

            word_desktop = (apps_dir / "o365-wine-word.desktop").read_text(encoding="utf-8")
            self.assertIn("Exec=/home/user/.local/bin/o365-wine run word %F", word_desktop)
            self.assertIn("wordprocessingml.document", word_desktop)

            removed = uninstall_desktop_entries(
                apps_dir=apps_dir, icons_dir=icons_dir, bin_dir=bin_dir
            )
            self.assertEqual(len(removed), 12)
            self.assertFalse((apps_dir / "o365-wine-word.desktop").exists())

    def test_doctor_runs_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(prefix=str(Path(tmp) / "nonexistent-prefix"))
            checks = run_doctor(cfg)
            names = [c.name for c in checks]
            self.assertIn("Wine runner", names)
            self.assertIn("Disk space", names)
            self.assertIn("Office prefix", names)

    def test_cli_status_and_config_show(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["status"])
        self.assertEqual(rc, 0)
        self.assertIn("o365-wine", buf.getvalue())

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = main(["config", "show"])
        self.assertEqual(rc2, 0)
        self.assertIn('"product_id"', buf2.getvalue())


if __name__ == "__main__":
    unittest.main()
