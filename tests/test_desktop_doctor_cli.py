"""Tests for desktop integration, doctor diagnostics, and CLI subcommands."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from o365_wine.cli import main
from o365_wine.config import Config
from o365_wine.desktop import install_desktop_entries, uninstall_desktop_entries
from o365_wine.doctor import run_doctor
from o365_wine.prefix import run_winetricks
from o365_wine.runners import WineRunner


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

    def test_doctor_fails_when_cabextract_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(prefix=str(Path(tmp) / "nonexistent-prefix"))
            real_which = __import__("shutil").which
            with patch(
                "o365_wine.doctor.shutil.which",
                side_effect=lambda name: None if name == "cabextract" else real_which(name),
            ):
                checks = run_doctor(cfg)
            cab = next(c for c in checks if c.name == "cabextract")
            self.assertEqual(cab.status, "FAIL")

    def test_run_winetricks_requires_cabextract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(prefix=str(Path(tmp) / "prefix"))
            runner = WineRunner(
                name="wine-o365",
                kind="managed",
                bin_dir=Path(tmp),
                wine_bin=Path(tmp) / "wine",
            )
            with patch("o365_wine.prefix.shutil.which", return_value=None):
                with self.assertRaises(RuntimeError) as ctx:
                    run_winetricks(cfg, runner, ["msxml6"])
            self.assertIn("cabextract", str(ctx.exception))

            # Non-cabextract verbs like webview2 should not be blocked when cabextract is absent
            fake_wt = Path(tmp) / "winetricks"
            fake_wt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            with patch("o365_wine.prefix.shutil.which", return_value=None), patch(
                "o365_wine.prefix.subprocess.run"
            ) as mock_run:
                mock_run.return_value.returncode = 0
                failed = run_winetricks(cfg, runner, ["webview2"], winetricks_bin=fake_wt)
            self.assertEqual(failed, [])
            mock_run.assert_called_once()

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
