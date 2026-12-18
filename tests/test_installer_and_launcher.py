"""Tests for ODT configuration.xml generation and Linux-to-Wine path translation."""

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from o365_wine.config import Config
from o365_wine.installer import generate_odt_config
from o365_wine.launcher import launch_app, linux_to_wine_path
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

            cfg = Config(prefix_dir=str(prefix), disable_hw_acceleration=True)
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


if __name__ == "__main__":
    unittest.main()
