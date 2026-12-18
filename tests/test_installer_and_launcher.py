"""Tests for ODT configuration.xml generation and Linux-to-Wine path translation."""

import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from o365_wine.config import Config
from o365_wine.installer import generate_odt_config
from o365_wine.launcher import linux_to_wine_path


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


if __name__ == "__main__":
    unittest.main()
