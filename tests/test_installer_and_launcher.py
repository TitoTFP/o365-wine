"""Tests for ODT configuration.xml generation and Linux-to-Wine path translation."""

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from o365_wine.config import Config
from o365_wine.installer import generate_odt_config
from o365_wine.launcher import (
    _has_powerpoint_window,
    _is_powerpoint_main_window_title,
    _wait_for_powerpoint_main_window,
    _wait_for_powerpoint_teardown,
    launch_app,
    linux_to_wine_path,
)
from o365_wine.runners import WineRunner


class TestInstallerAndLauncher(unittest.TestCase):
    def test_generate_odt_config_valid_xml(self) -> None:
        cfg = Config(
            arch="win64",
            product_id="O365ProPlusRetail",
            language="id-id",
            channel="MonthlyEnterprise",
            office_version="16.0.18129.20158",
            shared_computer_licensing=True,
            excluded_apps=["Access", "Publisher"],
        )
        xml_text = generate_odt_config(cfg)
        root = ET.fromstring(xml_text)
        self.assertEqual(root.tag, "Configuration")

        add_el = root.find("Add")
        self.assertIsNotNone(add_el)
        self.assertEqual(add_el.attrib["OfficeClientEdition"], "64")
        self.assertEqual(add_el.attrib["Channel"], "MonthlyEnterprise")
        self.assertEqual(add_el.attrib["Version"], "16.0.18129.20158")

        prod_el = add_el.find("Product")
        self.assertEqual(prod_el.attrib["ID"], "O365ProPlusRetail")
        lang_el = prod_el.find("Language")
        self.assertEqual(lang_el.attrib["ID"], "id-id")

        excluded = [e.attrib["ID"] for e in prod_el.findall("ExcludeApp")]
        self.assertEqual(excluded, ["Access", "Publisher"])

        props = {p.attrib["Name"]: p.attrib["Value"] for p in root.findall("Property")}
        self.assertEqual(props["SharedComputerLicensing"], "1")
        self.assertEqual(props["FORCEAPPSHUTDOWN"], "FALSE")

    def test_linux_to_wine_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "laporan 2026.docx"
            doc.write_text("hello", encoding="utf-8")

            win_path = linux_to_wine_path(str(doc))
            self.assertTrue(win_path.startswith("Z:\\"))
            self.assertTrue(win_path.endswith("laporan 2026.docx"))
            self.assertNotIn("/", win_path)

        # Flags, URLs, and existing Windows paths pass through untouched
        self.assertEqual(linux_to_wine_path("/safe"), "Z:\\safe")
        self.assertEqual(linux_to_wine_path("--safe"), "--safe")
        self.assertEqual(linux_to_wine_path("https://example.com/a.docx"), "https://example.com/a.docx")
        self.assertEqual(linux_to_wine_path("C:\\Users\\tito\\a.docx"), "C:\\Users\\tito\\a.docx")

    def test_launch_app_heals_stale_hw_accel_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "prefix"
            office_dir = prefix / "drive_c" / "Program Files" / "Microsoft Office" / "root" / "Office16"
            office_dir.mkdir(parents=True)
            (office_dir / "EXCEL.EXE").write_bytes(b"MZ")
            user_reg = prefix / "user.reg"
            user_reg.write_text('"DisableHardwareAcceleration"=dword:00000000\n', encoding="utf-8")

            cfg = Config(prefix=str(prefix), disable_hw_acceleration=True)
            runner = WineRunner(
                name="wine-12.0-rc2-o365-wow64",
                kind="managed",
                bin_dir=Path(tmp),
                wine_bin=Path(tmp) / "wine",
            )
            fake_proc = mock.Mock(returncode=0)
            with mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_proc) as run_mock:
                rc = launch_app(cfg, runner, "excel")
                self.assertEqual(rc, 0)
                self.assertEqual(run_mock.call_count, 2)
                reg_cmd = run_mock.call_args_list[0].args[0]
                self.assertIn("DisableHardwareAcceleration", reg_cmd)
                self.assertIn("1", reg_cmd)

            # Once healed to dword:00000001, no extra `wine reg add` is invoked.
            user_reg.write_text('"DisableHardwareAcceleration"=dword:00000001\n', encoding="utf-8")
            with mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_proc) as run_mock:
                rc = launch_app(cfg, runner, "excel")
                self.assertEqual(rc, 0)
                self.assertEqual(run_mock.call_count, 1)

    def test_launch_app_heals_missing_proofing_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "prefix"
            office_dir = prefix / "drive_c" / "Program Files" / "Microsoft Office" / "root" / "Office16"
            proof_dir = office_dir / "PROOF"
            proof_dir.mkdir(parents=True)
            (office_dir / "WINWORD.EXE").write_bytes(b"MZ")
            (proof_dir / "msspell7.dll").write_bytes(b"MZ")
            (proof_dir / "MSSP7EN.LEX").write_bytes(b"LEX")
            user_reg = prefix / "user.reg"
            user_reg.write_text("[Software\\\\Microsoft\\\\Office\\\\16.0]\n", encoding="utf-8")

            cfg = Config(prefix=str(prefix), disable_hw_acceleration=True)
            runner = WineRunner(
                name="wine-12.0-rc2-o365-wow64",
                kind="managed",
                bin_dir=Path(tmp),
                wine_bin=Path(tmp) / "wine",
            )
            fake_proc = mock.Mock(returncode=0)
            with mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_proc) as run_mock:
                rc = launch_app(cfg, runner, "word")
                self.assertEqual(rc, 0)
                self.assertEqual(run_mock.call_count, 2)
                regedit_cmd = run_mock.call_args_list[0].args[0]
                self.assertIn("regedit", regedit_cmd)
                reg_content = (prefix / "o365-wine-proofing.reg").read_text(encoding="utf-8")
                self.assertIn("Override\\en-US", reg_content)
                self.assertNotIn("Override\\es-ES", reg_content)

            # An empty key or an override for a different language must still trigger repair.
            user_reg.write_text(
                "[Software\\\\Microsoft\\\\Shared Tools\\\\Proofing Tools\\\\1.0\\\\Override\\\\en-US]\n"
                "[Software\\\\Microsoft\\\\Shared Tools\\\\Proofing Tools\\\\1.0\\\\Override\\\\es-ES]\n"
                '"DLL"="a"\n"LEX"="b"\n"DLL64"="a"\n"LEX64"="b"\n',
                encoding="utf-8",
            )
            with mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_proc) as run_mock:
                rc = launch_app(cfg, runner, "word")
                self.assertEqual(rc, 0)
                self.assertEqual(run_mock.call_count, 2)

            # Once all required values for the installed lexicon are present, regedit is not invoked again.
            user_reg.write_text(
                "[Software\\\\Microsoft\\\\Shared Tools\\\\Proofing Tools\\\\1.0\\\\Override\\\\en-US]\n"
                '"DLL"="C:\\\\Program Files\\\\Microsoft Office\\\\root\\\\Office16\\\\PROOF\\\\msspell7.dll"\n'
                '"LEX"="C:\\\\Program Files\\\\Microsoft Office\\\\root\\\\Office16\\\\PROOF\\\\MSSP7EN.LEX"\n'
                '"DLL64"="C:\\\\Program Files\\\\Microsoft Office\\\\root\\\\Office16\\\\PROOF\\\\msspell7.dll"\n'
                '"LEX64"="C:\\\\Program Files\\\\Microsoft Office\\\\root\\\\Office16\\\\PROOF\\\\MSSP7EN.LEX"\n',
                encoding="utf-8",
            )
            with mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_proc) as run_mock:
                rc = launch_app(cfg, runner, "word")
                self.assertEqual(rc, 0)
                self.assertEqual(run_mock.call_count, 1)

    def test_launch_powerpoint_with_file_uses_warm_ipc_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "prefix"
            office_dir = prefix / "drive_c" / "Program Files" / "Microsoft Office" / "root" / "Office16"
            office_dir.mkdir(parents=True)
            (office_dir / "POWERPNT.EXE").write_bytes(b"MZ")
            deck = Path(tmp) / "slides.pptx"
            deck.write_bytes(b"PK")

            cfg = Config(prefix=str(prefix), disable_hw_acceleration=True)
            runner = WineRunner(
                name="wine-12.0-rc2-o365-wow64",
                kind="managed",
                bin_dir=Path(tmp),
                wine_bin=Path(tmp) / "wine",
            )
            fake_main = mock.Mock()
            fake_main.wait.return_value = 0
            fake_ipc = mock.Mock(returncode=0)

            with (
                mock.patch("o365_wine.launcher._powerpoint_pids", return_value=set()),
                mock.patch("o365_wine.launcher._wait_for_powerpoint_main_window", return_value=True),
                mock.patch("o365_wine.launcher.subprocess.Popen", return_value=fake_main) as popen_mock,
                mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_ipc) as run_mock,
            ):
                rc = launch_app(cfg, runner, "powerpoint", files=[str(deck)])
                self.assertEqual(rc, 0)
                popen_mock.assert_called_once()
                self.assertIn("/EMBEDDING", popen_mock.call_args.args[0])
                self.assertNotIn("slides.pptx", " ".join(popen_mock.call_args.args[0]))
                run_mock.assert_called_once()
                self.assertTrue(any(a.endswith("slides.pptx") for a in run_mock.call_args.args[0]))

            # If hidden /EMBEDDING instance never becomes ready, terminate it so no orphan lingers.
            fake_stuck = mock.Mock()
            fake_stuck.poll.return_value = None
            fake_stuck.wait.return_value = -15
            with (
                mock.patch("o365_wine.launcher._powerpoint_pids", return_value=set()),
                mock.patch("o365_wine.launcher._wait_for_powerpoint_main_window", return_value=False),
                mock.patch("o365_wine.launcher.subprocess.Popen", return_value=fake_stuck),
                mock.patch("o365_wine.launcher.subprocess.run") as run_mock,
            ):
                rc = launch_app(cfg, runner, "powerpoint", files=[str(deck)])
                self.assertEqual(rc, -15)
                fake_stuck.terminate.assert_called_once()
                run_mock.assert_not_called()

            # When PowerPoint is already running with an open window, hand off directly via subprocess.run.
            with (
                mock.patch("o365_wine.launcher._powerpoint_pids", return_value={1234}),
                mock.patch("o365_wine.launcher._has_powerpoint_window", return_value=True),
                mock.patch("o365_wine.launcher.subprocess.Popen") as popen_mock,
                mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_ipc) as run_mock,
            ):
                rc = launch_app(cfg, runner, "powerpoint", files=[str(deck)])
                self.assertEqual(rc, 0)
                popen_mock.assert_not_called()
                run_mock.assert_called_once()

            # When PowerPoint is mid-teardown (in /proc with no window), wait for exit then warm-start.
            with (
                mock.patch("o365_wine.launcher._powerpoint_pids", side_effect=[{1234}, {1234}, set()]),
                mock.patch("o365_wine.launcher._has_powerpoint_window", return_value=False),
                mock.patch("o365_wine.launcher._wait_for_powerpoint_main_window", return_value=True),
                mock.patch("o365_wine.launcher.time.sleep"),
                mock.patch("o365_wine.launcher.subprocess.Popen", return_value=fake_main) as popen_mock,
                mock.patch("o365_wine.launcher.subprocess.run", return_value=fake_ipc) as run_mock,
            ):
                rc = launch_app(cfg, runner, "powerpoint", files=[str(deck)])
                self.assertEqual(rc, 0)
                popen_mock.assert_called_once()
                run_mock.assert_called_once()

    def test_powerpoint_window_title_matching_and_teardown_wait(self) -> None:
        self.assertTrue(_is_powerpoint_main_window_title("0x0420000a  0 host PowerPoint"))
        self.assertTrue(_is_powerpoint_main_window_title("0x0420000a  0 host PowerPoint (Unlicensed Product)"))
        self.assertTrue(_is_powerpoint_main_window_title("0x0420000a  0 host slides - PowerPoint"))
        self.assertTrue(_is_powerpoint_main_window_title("0x0420000a  0 host slides - PowerPoint (Unlicensed Product)"))
        self.assertTrue(_is_powerpoint_main_window_title("0x0420000a  0 host slides (v2) - PowerPoint"))
        self.assertFalse(_is_powerpoint_main_window_title("0x04400001  0 host Opening - PowerPoint"))
        self.assertFalse(_is_powerpoint_main_window_title("0x04400001  0 host Opening - PowerPoint (Unlicensed Product)"))
        self.assertFalse(_is_powerpoint_main_window_title("0x04200005  0 host Microsoft PowerPoint"))
        self.assertFalse(_is_powerpoint_main_window_title("0x04200006  0 host Sign in to set up Office"))

        # _has_powerpoint_window filters by prefix PIDs so another prefix's window does not bypass teardown.
        other_prefix_win = mock.Mock(returncode=0, stdout="0x0420000a  0 9999 host slides - PowerPoint\n")
        with (
            mock.patch("o365_wine.launcher.shutil.which", return_value="/usr/bin/wmctrl"),
            mock.patch("o365_wine.launcher.subprocess.run", return_value=other_prefix_win),
        ):
            self.assertFalse(_has_powerpoint_window({"DISPLAY": ":0"}, pids={1234}))
            self.assertTrue(_has_powerpoint_window({"DISPLAY": ":0"}, pids={9999}))

        # When wmctrl is absent, _has_powerpoint_window falls back to visible X11 window probing.
        with (
            mock.patch("o365_wine.launcher.shutil.which", return_value=None),
            mock.patch("o365_wine.launcher._has_powerpoint_x11_window", return_value=False) as x11_mock,
        ):
            self.assertFalse(_has_powerpoint_window({"DISPLAY": ":0"}, pids={1234}))
            x11_mock.assert_called_once_with({"DISPLAY": ":0"}, pids={1234}, visible_only=True)

        # Active window returns True immediately without sleeping.
        with (
            mock.patch("o365_wine.launcher._powerpoint_pids", return_value={1234}),
            mock.patch("o365_wine.launcher._has_powerpoint_window", return_value=True),
            mock.patch("o365_wine.launcher.time.sleep") as sleep_mock,
        ):
            self.assertTrue(_wait_for_powerpoint_teardown(Path("/tmp/prefix"), {"DISPLAY": ":0"}))
            sleep_mock.assert_not_called()

        # Unavailable wmctrl preserves existing running-process behavior without sleeping.
        with (
            mock.patch("o365_wine.launcher._powerpoint_pids", return_value={1234}),
            mock.patch("o365_wine.launcher._has_powerpoint_window", return_value=None),
            mock.patch("o365_wine.launcher.time.sleep") as sleep_mock,
        ):
            self.assertTrue(_wait_for_powerpoint_teardown(Path("/tmp/prefix"), {"DISPLAY": ":0"}))
            sleep_mock.assert_not_called()

        # Windowless exiting process waits until /proc clears and returns False.
        with (
            mock.patch("o365_wine.launcher._powerpoint_pids", side_effect=[{1234}, {1234}, set()]),
            mock.patch("o365_wine.launcher._has_powerpoint_window", return_value=False),
            mock.patch("o365_wine.launcher.time.sleep") as sleep_mock,
        ):
            self.assertFalse(_wait_for_powerpoint_teardown(Path("/tmp/prefix"), {"DISPLAY": ":0"}, timeout=5.0))
            self.assertEqual(sleep_mock.call_count, 2)

    def test_wait_for_powerpoint_main_window_timeout_returns_false_with_wmctrl(self) -> None:
        fake_proc = mock.Mock()
        fake_proc.poll.return_value = None
        splash_and_modal = mock.Mock(
            returncode=0,
            stdout="0x01 0 host Opening - PowerPoint\n0x02 0 host Microsoft PowerPoint\n",
        )

        # Hidden /EMBEDDING window found via X11 returns True.
        with (
            mock.patch("o365_wine.launcher._powerpoint_pids", return_value={1234}),
            mock.patch("o365_wine.launcher._has_powerpoint_x11_window", return_value=True) as x11_mock,
            mock.patch("o365_wine.launcher.time.sleep"),
        ):
            self.assertTrue(
                _wait_for_powerpoint_main_window(fake_proc, {"DISPLAY": ":0"}, prefix_path=Path("/tmp/prefix"), timeout=0.1)
            )
            x11_mock.assert_called_once_with({"DISPLAY": ":0"}, pids={1234}, visible_only=False)

        # When X11 is unavailable and wmctrl sees only splash/modal, timeout returns False.
        with (
            mock.patch("o365_wine.launcher._has_powerpoint_x11_window", return_value=None),
            mock.patch("o365_wine.launcher.shutil.which", return_value="/usr/bin/wmctrl"),
            mock.patch("o365_wine.launcher.subprocess.run", return_value=splash_and_modal),
            mock.patch("o365_wine.launcher.time.sleep"),
        ):
            self.assertFalse(_wait_for_powerpoint_main_window(fake_proc, {"DISPLAY": ":0"}, timeout=0.01))

        # Native Wayland (winewayland.drv without winex11.drv) falls back to timed wait even when DISPLAY is set.
        with (
            mock.patch("o365_wine.launcher._powerpoint_pids", return_value={1234}),
            mock.patch("o365_wine.launcher._uses_native_wayland", return_value=True),
            mock.patch("o365_wine.launcher._has_powerpoint_x11_window") as x11_mock,
            mock.patch("o365_wine.launcher.time.sleep"),
        ):
            self.assertTrue(
                _wait_for_powerpoint_main_window(fake_proc, {"DISPLAY": ":0"}, prefix_path=Path("/tmp/prefix"), timeout=0.01)
            )
            x11_mock.assert_not_called()
            self.assertIsNone(_has_powerpoint_window({"DISPLAY": ":0"}, pids={1234}))

        # When both X11 and wmctrl fail, fall back to timed wait and proceed.
        wmctrl_unsupported = mock.Mock(returncode=1, stdout="")
        with (
            mock.patch("o365_wine.launcher._has_powerpoint_x11_window", return_value=None),
            mock.patch("o365_wine.launcher.shutil.which", return_value="/usr/bin/wmctrl"),
            mock.patch("o365_wine.launcher.subprocess.run", return_value=wmctrl_unsupported),
            mock.patch("o365_wine.launcher.time.sleep"),
        ):
            self.assertTrue(_wait_for_powerpoint_main_window(fake_proc, {"DISPLAY": ":0"}, timeout=0.01))


if __name__ == "__main__":
    unittest.main()
