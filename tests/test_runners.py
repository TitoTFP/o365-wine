"""Tests for Wine runner detection, version parsing, selection, and env construction."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from o365_wine.config import Config
from o365_wine.runners import (
    WineRunner,
    build_wine_env,
    detect_runners,
    parse_wine_version,
    select_runner,
    wait_for_wineserver,
)


class TestRunners(unittest.TestCase):
    def test_parse_wine_version(self) -> None:
        self.assertEqual(parse_wine_version("wine-10.20"), (10, 20))
        self.assertEqual(parse_wine_version("wine-9.0 (Staging)"), (9, 0))
        self.assertEqual(parse_wine_version("wine-6.0.3 (Ubuntu 6.0.3~repack-1)"), (6, 0))
        self.assertEqual(parse_wine_version("unknown"), (0, 0))

    def test_detect_managed_and_proton_runners(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            managed_bin = home / ".local/share/o365-wine/runners/wine-10.2-wow64/bin"
            managed_bin.mkdir(parents=True)
            (managed_bin / "wine").write_text("#!/bin/sh\necho wine-10.2\n", encoding="utf-8")
            (managed_bin / "wineserver").write_text("#!/bin/sh\n", encoding="utf-8")

            proton_bin = home / ".steam/root/compatibilitytools.d/GE-Proton10-1/files/bin"
            proton_bin.mkdir(parents=True)
            (proton_bin / "wine").write_text("#!/bin/sh\necho wine-10.0\n", encoding="utf-8")

            runners = detect_runners(
                runners_dir=home / ".local/share/o365-wine/runners",
                home=home,
                probe=False,
            )
            names = {r.name for r in runners}
            self.assertIn("wine-10.2-wow64", names)
            self.assertIn("GE-Proton10-1", names)

    def test_select_runner_prefers_modern(self) -> None:
        cfg = Config(prefix="/tmp/o365-test")
        old_sys = WineRunner(
            name="system-wine",
            kind="system",
            bin_dir=Path("/usr/bin"),
            wine_bin=Path("/usr/bin/wine"),
            version_raw="wine-6.0.3",
            version_tuple=(6, 0),
        )
        modern_managed = WineRunner(
            name="wine-10.20-wow64",
            kind="managed",
            bin_dir=Path("/opt/runners/wine-10.20/bin"),
            wine_bin=Path("/opt/runners/wine-10.20/bin/wine"),
            version_raw="wine-10.20",
            version_tuple=(10, 20),
        )

        selected = select_runner(cfg, runners=[old_sys, modern_managed])
        self.assertIsNotNone(selected)
        self.assertEqual(selected.name, "wine-10.20-wow64")

        o365_patched = WineRunner(
            name="wine-12.0-rc2-o365-wow64",
            kind="managed",
            bin_dir=Path("/opt/runners/wine-12.0-rc2-o365-wow64/bin"),
            wine_bin=Path("/opt/runners/wine-12.0-rc2-o365-wow64/bin/wine"),
            version_raw="wine-12.0-rc2",
            version_tuple=(12, 0),
        )
        stock_12 = WineRunner(
            name="wine-12.0-rc2-amd64-wow64",
            kind="managed",
            bin_dir=Path("/opt/runners/wine-12.0-rc2-amd64-wow64/bin"),
            wine_bin=Path("/opt/runners/wine-12.0-rc2-amd64-wow64/bin/wine"),
            version_raw="wine-12.0-rc2",
            version_tuple=(12, 0),
        )
        selected_patched = select_runner(cfg, runners=[stock_12, o365_patched])
        self.assertIsNotNone(selected_patched)
        self.assertEqual(selected_patched.name, "wine-12.0-rc2-o365-wow64")

        explicit = select_runner(cfg, override="system-wine", runners=[old_sys, modern_managed])
        self.assertEqual(explicit.name, "system-wine")

    def test_build_wine_env(self) -> None:
        cfg = Config(prefix="/tmp/my-o365", arch="win64")
        runner = WineRunner(
            name="wine-10.20",
            kind="managed",
            bin_dir=Path("/opt/wine10/bin"),
            wine_bin=Path("/opt/wine10/bin/wine"),
            wineserver_bin=Path("/opt/wine10/bin/wineserver"),
        )
        env = build_wine_env(cfg, runner)
        self.assertEqual(env["WINEPREFIX"], "/tmp/my-o365")
        self.assertEqual(env["WINEARCH"], "win64")
        self.assertEqual(env["WINE"], "/opt/wine10/bin/wine")
        self.assertEqual(env["WINESERVER"], "/opt/wine10/bin/wineserver")
        self.assertTrue(env["PATH"].startswith("/opt/wine10/bin:"))
        self.assertIn("riched20=n,b", env["WINEDLLOVERRIDES"])

        # WoW64 runner should force WINEARCH=win64 even when cfg.arch == win32
        wow64_runner = WineRunner(
            name="wine-12.0-rc2-amd64-wow64",
            kind="managed",
            bin_dir=Path("/opt/wine12/bin"),
            wine_bin=Path("/opt/wine12/bin/wine"),
        )
        env_wow64 = build_wine_env(Config(prefix="/tmp/my-o365", arch="win32"), wow64_runner)
        self.assertEqual(env_wow64["WINEARCH"], "win64")

    def test_wait_for_wineserver_kills_on_timeout(self) -> None:
        runner = WineRunner(
            name="wine-o365",
            kind="managed",
            bin_dir=Path("/opt/wine/bin"),
            wine_bin=Path("/opt/wine/bin/wine"),
            wineserver_bin=Path("/opt/wine/bin/wineserver"),
        )
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            if len(calls) == 1:
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 15))
            return subprocess.CompletedProcess(cmd, 0)

        with patch("o365_wine.runners.subprocess.run", side_effect=fake_run):
            wait_for_wineserver(runner, {"WINEPREFIX": "/tmp/p"}, timeout=5)

        self.assertEqual(
            calls,
            [
                ["/opt/wine/bin/wineserver", "-w"],
                ["/opt/wine/bin/wineserver", "-k"],
                ["/opt/wine/bin/wineserver", "-w"],
            ],
        )


if __name__ == "__main__":
    unittest.main()
