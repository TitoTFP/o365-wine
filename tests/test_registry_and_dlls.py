"""Tests for Office 365 registry compatibility patches and Click-to-Run DLL shims."""

import tempfile
import unittest
from pathlib import Path

from o365_wine.config import Config
from o365_wine.dlls import (
    find_installed_apps,
    sync_click_to_run_dlls,
)
from o365_wine.registry import (
    generate_compat_registry,
    inspect_registry_patches,
    write_compat_registry,
)


class TestRegistryAndDlls(unittest.TestCase):
    def test_generate_compat_registry_defaults(self) -> None:
        cfg = Config(shared_computer_licensing=True, max_gl_version=0x30002)
        reg = generate_compat_registry(cfg)
        self.assertIn("Windows Registry Editor Version 5.00", reg)
        self.assertIn('"Version"="win10"', reg)
        self.assertNotIn('"max_version_factory"=dword:00000000', reg)
        self.assertIn('"MaxVersionGL"=dword:00030002', reg)
        self.assertIn('"riched20"="native,builtin"', reg)
        self.assertIn('"O365HomePremRetail"=dword:00000002', reg)
        self.assertIn('"SharedComputerLicensing"="1"', reg)
        self.assertIn('"DisableHardwareAcceleration"=dword:00000001', reg)
        self.assertIn('"DisableAADWAM"=dword:00000001', reg)
        self.assertIn('"DisableMSAWAM"=dword:00000001', reg)
        self.assertIn('"TestGate.DisableBrokerForOneAuth"="true"', reg)
        self.assertIn('"CG.EnableOneAuthChangeGates"="true"', reg)
        self.assertIn("DCACC5CDCA7A3DF4F90749455BED1516", reg)
        self.assertIn('"Calibri"="Carlito"', reg)

        # Fresh prefixes without installed Office PROOF files must not pre-register nonexistent lexicons.
        with tempfile.TemporaryDirectory() as tmp:
            fresh_cfg = Config(prefix=tmp)
            self.assertNotIn("Proofing Tools\\1.0\\Override", generate_compat_registry(fresh_cfg))

            proof_dir = Path(tmp) / "drive_c/Program Files/Microsoft Office/root/Office16/PROOF"
            proof_dir.mkdir(parents=True)
            (proof_dir / "msspell7.dll").write_bytes(b"MZ")
            (proof_dir / "MSSP7EN.LEX").write_bytes(b"LEX")
            installed_reg = generate_compat_registry(fresh_cfg)
            self.assertIn("Proofing Tools\\1.0\\Override\\en-US", installed_reg)
            self.assertIn(
                '"DLL64"="C:\\\\Program Files\\\\Microsoft Office\\\\root\\\\Office16\\\\PROOF\\\\msspell7.dll"',
                installed_reg,
            )
            self.assertIn(
                '"LEX64"="C:\\\\Program Files\\\\Microsoft Office\\\\root\\\\Office16\\\\PROOF\\\\MSSP7EN.LEX"',
                installed_reg,
            )
            self.assertNotIn("Proofing Tools\\1.0\\Override\\es-ES", installed_reg)

        cfg_d2d = Config(disable_direct2d=True)
        self.assertIn('"max_version_factory"=dword:00000000', generate_compat_registry(cfg_d2d))

    def test_write_and_inspect_registry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp)
            cfg = Config(prefix=str(prefix))
            reg_file = write_compat_registry(cfg)
            self.assertTrue(reg_file.is_file())

            # Simulate Wine importing into user.reg and system.reg
            reg_text = reg_file.read_text(encoding="utf-8")
            (prefix / "user.reg").write_text(reg_text, encoding="utf-8")
            (prefix / "system.reg").write_text(reg_text, encoding="utf-8")
            status = inspect_registry_patches(prefix)
            self.assertTrue(all(status.values()), f"Expected all patches active, got {status}")

    def test_sync_click_to_run_dlls_and_find_apps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp)
            c2r = prefix / "drive_c/Program Files/Common Files/Microsoft Shared/ClickToRun"
            office16 = prefix / "drive_c/Program Files/Microsoft Office/root/Office16"
            c2r.mkdir(parents=True)
            office16.mkdir(parents=True)

            for dll in ("AppvIsvSubsystems64.dll", "AppvIsvStream64.dll", "C2R64.dll"):
                (c2r / dll).write_bytes(b"MZ-fake-dll-" + dll.encode())

            (office16 / "WINWORD.EXE").write_bytes(b"MZ")
            (office16 / "EXCEL.EXE").write_bytes(b"MZ")

            res1 = sync_click_to_run_dlls(prefix)
            self.assertEqual(
                set(res1.copied),
                {"AppvIsvSubsystems64.dll", "AppvIsvStream64.dll", "C2R64.dll"},
            )
            self.assertEqual(res1.unchanged, [])

            # Second sync should report all 3 unchanged
            res2 = sync_click_to_run_dlls(prefix)
            self.assertEqual(res2.copied, [])
            self.assertEqual(
                set(res2.unchanged),
                {"AppvIsvSubsystems64.dll", "AppvIsvStream64.dll", "C2R64.dll"},
            )

            apps = find_installed_apps(prefix)
            self.assertEqual(set(apps.keys()), {"word", "excel"})

    def test_sync_replaces_dangling_reparse_point_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp)
            c2r = prefix / "drive_c/Program Files/Common Files/Microsoft Shared/ClickToRun"
            office16 = prefix / "drive_c/Program Files/Microsoft Office/root/Office16"
            c2r.mkdir(parents=True)
            office16.mkdir(parents=True)

            (c2r / "C2R64.dll").write_bytes(b"MZ-real-c2r64")
            dangling = office16 / "C2R64.dll"
            dangling.symlink_to(".REPARSE_POINT/C2R64.dll//missing-target")
            self.assertTrue(dangling.is_symlink())
            self.assertFalse(dangling.exists())

            res = sync_click_to_run_dlls(prefix)
            self.assertIn("C2R64.dll", res.copied)
            self.assertFalse(dangling.is_symlink())
            self.assertEqual(dangling.read_bytes(), b"MZ-real-c2r64")

    def test_sync_mirrors_vfs_proof_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp)
            c2r = prefix / "drive_c/Program Files/Common Files/Microsoft Shared/ClickToRun"
            office16 = prefix / "drive_c/Program Files/Microsoft Office/root/Office16"
            vfs_proof = prefix / "drive_c/Program Files/Microsoft Office/root/vfs/ProgramFilesCommonX64/Microsoft Shared/PROOF"
            c2r.mkdir(parents=True)
            office16.mkdir(parents=True)
            vfs_proof.mkdir(parents=True)
            (vfs_proof / "MSLID.DLL").write_bytes(b"MZ")

            sync_click_to_run_dlls(prefix)
            mirrored = prefix / "drive_c/Program Files/Common Files/Microsoft Shared/PROOF"
            self.assertTrue(mirrored.is_symlink())
            self.assertEqual(mirrored.resolve(), vfs_proof.resolve())


if __name__ == "__main__":
    unittest.main()
