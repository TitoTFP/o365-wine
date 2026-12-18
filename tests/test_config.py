"""Tests for configuration loading, saving, and env overrides."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from o365_wine.config import Config, load_config, save_config


class TestConfig(unittest.TestCase):
    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = Config(
                prefix="/tmp/custom-prefix",
                runner="wine-10.0-wow64",
                arch="win64",
                product_id="O365ProPlusRetail",
                language="id-id",
                shared_computer_licensing=True,
                enable_webview2=True,
            )
            save_config(cfg, path=cfg_path)
            loaded = load_config(path=cfg_path)

            self.assertEqual(loaded.prefix, "/tmp/custom-prefix")
            self.assertEqual(loaded.runner, "wine-10.0-wow64")
            self.assertEqual(loaded.product_id, "O365ProPlusRetail")
            self.assertEqual(loaded.language, "id-id")
            self.assertTrue(loaded.shared_computer_licensing)
            self.assertTrue(loaded.enable_webview2)

    def test_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "missing.json"
            env = {
                "O365_PREFIX": "/tmp/env-prefix",
                "O365_PRODUCT": "Home2024Retail",
                "O365_LANG": "id-id",
                "O365_ARCH": "win32",
                "O365_SCA": "1",
                "O365_WEBVIEW2": "true",
                "O365_WINETRICKS": "corefonts msxml6",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                loaded = load_config(path=cfg_path)

            self.assertEqual(loaded.prefix, "/tmp/env-prefix")
            self.assertEqual(loaded.product_id, "Home2024Retail")
            self.assertEqual(loaded.language, "id-id")
            self.assertEqual(loaded.arch, "win32")
            self.assertEqual(loaded.office_arch_bits, "32")
            self.assertTrue(loaded.shared_computer_licensing)
            self.assertTrue(loaded.enable_webview2)
            self.assertEqual(loaded.winetricks_verbs, ["corefonts", "msxml6"])


if __name__ == "__main__":
    unittest.main()
