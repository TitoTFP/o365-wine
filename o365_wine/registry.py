"""Windows Registry compatibility patches for Microsoft Office 365 under Wine."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, List

from .config import Config, PRODUCT_PRESETS
from .runners import WineRunner, build_wine_env


def generate_compat_registry(cfg: Config) -> str:
    """Generate a Windows Registry (.reg) patch tailored for Office 365 on Wine."""
    lines: List[str] = [
        "Windows Registry Editor Version 5.00",
        "",
        "; o365-wine compatibility layer registry patches",
        "",
        "; Target Windows 10 for Microsoft 365 Click-to-Run & OAuth",
        "[HKEY_CURRENT_USER\\Software\\Wine]",
        '"Version"="win10"',
        "",
        "; Critical DLL overrides required by Word, Excel, PowerPoint, and ODT",
        "[HKEY_CURRENT_USER\\Software\\Wine\\DllOverrides]",
        '"riched20"="native,builtin"',
        '"msxml6"="native,builtin"',
        '"gdiplus"="native,builtin"',
        '"*msvcp140"="native,builtin"',
        '"*vcruntime140"="native,builtin"',
        '"*vcruntime140_1"="native,builtin"',
        "",
    ]

    if cfg.disable_direct2d:
        lines.extend(
            [
                "; Prevent Direct2D black-window / canvas rendering crashes",
                "[HKEY_CURRENT_USER\\Software\\Wine\\Direct2D]",
                '"max_version_factory"=dword:00000000',
                "",
            ]
        )

    if cfg.max_gl_version is not None:
        lines.extend(
            [
                "; Optional OpenGL cap for older GPUs/drivers",
                "[HKEY_CURRENT_USER\\Software\\Wine\\Direct3D]",
                f'"MaxVersionGL"=dword:{cfg.max_gl_version:08x}',
                "",
            ]
        )

    if cfg.disable_hw_acceleration:
        lines.extend(
            [
                "; Disable Office hardware graphics acceleration for stable UI under Wine",
                "[HKEY_CURRENT_USER\\Software\\Microsoft\\Office\\16.0\\Common\\Graphics]",
                '"DisableHardwareAcceleration"=dword:00000001',
                "",
            ]
        )

    if cfg.disable_wam:
        lines.extend(
            [
                "; Route Microsoft 365 sign-in through embedded browser instead of missing Windows WAM",
                "[HKEY_CURRENT_USER\\Software\\Microsoft\\Office\\16.0\\Common\\Identity]",
                '"DisableAADWAM"=dword:00000001',
                '"DisableMSAWAM"=dword:00000001',
                '"DisableADALatopWAMOverride"=dword:00000001',
                '"EnableADAL"=dword:00000001',
                "",
                "; Disable OneAuth WAM broker via ExternalFeatureOverrides so Office 365 uses embedded browser OAuth",
            ]
        )
        for app in ("all", "excel", "word", "powerpoint", "onenote"):
            lines.extend(
                [
                    f"[HKEY_CURRENT_USER\\Software\\Microsoft\\Office\\16.0\\Common\\ExperimentConfigs\\ExternalFeatureOverrides\\{app}]",
                    '"Microsoft.Office.Identity.TestGate.DisableBrokerForOneAuth"="true"',
                    '"Microsoft.Office.Identity.CG.EnableOneAuthChangeGates"="true"',
                    '"TestGate.DisableBrokerForOneAuth"="true"',
                    '"CG.EnableOneAuthChangeGates"="true"',
                    "",
                ]
            )

    # Token-based vNext licensing (avoids broken Windows SPP activation under Wine)
    lines.extend(
        [
            "; Enable Microsoft 365 vNext account-based token licensing",
            "[HKEY_CURRENT_USER\\Software\\Microsoft\\Office\\16.0\\Common\\Licensing\\LicensingNext]",
        ]
    )
    products = set(PRODUCT_PRESETS.keys())
    products.add(cfg.product_id)
    for product in sorted(products):
        lines.append(f'"{product}"=dword:00000002')
    lines.append("")

    if cfg.shared_computer_licensing:
        lines.extend(
            [
                "; Shared Computer Activation (for M365 Business/Enterprise accounts)",
                "[HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Office\\ClickToRun\\Configuration]",
                '"SharedComputerLicensing"="1"',
                "",
            ]
        )

    msptls_vfs = (
        "C:\\\\Program Files (x86)\\\\Microsoft Office\\\\root\\\\vfs\\\\ProgramFilesCommonX86\\\\Microsoft Shared\\\\Office16\\\\MSPTLS.DLL"
        if cfg.arch in ("win32", "32")
        else "C:\\\\Program Files\\\\Microsoft Office\\\\root\\\\vfs\\\\ProgramFilesCommonX64\\\\Microsoft Shared\\\\Office16\\\\MSPTLS.DLL"
    )
    lines.extend(
        [
            "; Register Office Click-to-Run MSPTLS.DLL MSI component so Word FLoadPTLS succeeds (avoids error 6)",
            "[HKEY_LOCAL_MACHINE\\Software\\Microsoft\\Windows\\CurrentVersion\\Installer\\UserData\\S-1-5-18\\Components\\DCACC5CDCA7A3DF4F90749455BED1516]",
            f'"00000000000000000000000000000000"="{msptls_vfs}"',
            "",
            "; Suppress first-run opt-in dialogs that can stall under Wine",
            "[HKEY_CURRENT_USER\\Software\\Microsoft\\Office\\16.0\\Common\\General]",
            '"ShownFirstRunOptin"=dword:00000001',
            "",
            "; Crisp font rendering (ClearType / RGB smoothing)",
            "[HKEY_CURRENT_USER\\Control Panel\\Desktop]",
            '"FontSmoothing"="2"',
            '"FontSmoothingType"=dword:00000002',
            '"FontSmoothingGamma"=dword:00000578',
            '"FontSmoothingOrientation"=dword:00000001',
            "",
            "; Metric-compatible Linux font fallbacks for Microsoft Office fonts",
            "[HKEY_CURRENT_USER\\Software\\Wine\\Fonts\\Replacements]",
            '"Calibri"="Carlito"',
            '"Cambria"="Caladea"',
            '"Segoe UI"="Liberation Sans"',
            '"Consolas"="Liberation Mono"',
            "",
        ]
    )

    return "\n".join(lines)


def write_compat_registry(cfg: Config) -> Path:
    cfg.prefix_path.mkdir(parents=True, exist_ok=True)
    reg_file = cfg.prefix_path / "o365-wine-compat.reg"
    reg_file.write_text(generate_compat_registry(cfg), encoding="utf-8")
    return reg_file


def apply_registry_patches(cfg: Config, runner: WineRunner) -> Path:
    """Write and import the Office 365 compatibility registry patches into the prefix."""
    reg_file = write_compat_registry(cfg)
    env = build_wine_env(cfg, runner)
    subprocess.run(
        [str(runner.wine_bin), "regedit", "/S", str(reg_file)],
        env=env,
        check=True,
    )
    if runner.wineserver_bin:
        subprocess.run([str(runner.wineserver_bin), "-w"], env=env, check=False)
    return reg_file


def inspect_registry_patches(prefix_path: Path) -> Dict[str, bool]:
    """Check user.reg and system.reg in a Wine prefix to verify which compatibility patches are present."""
    user_reg = prefix_path / "user.reg"
    system_reg = prefix_path / "system.reg"
    sys_content = (
        system_reg.read_text(encoding="utf-8", errors="ignore")
        if system_reg.is_file()
        else ""
    )
    if not user_reg.is_file():
        return {
            "wam_disabled": False,
            "oneauth_broker_disabled": False,
            "dll_overrides": False,
            "vnext_licensing": False,
            "hw_accel_disabled": False,
            "msptls_msi_registered": "DCACC5CDCA7A3DF4F90749455BED1516" in sys_content,
            "font_smoothing": False,
        }

    content = user_reg.read_text(encoding="utf-8", errors="ignore")
    return {
        "wam_disabled": "DisableAADWAM" in content and "DisableMSAWAM" in content,
        "oneauth_broker_disabled": "DisableBrokerForOneAuth" in content,
        "dll_overrides": '"riched20"="native,builtin"' in content,
        "vnext_licensing": "LicensingNext" in content,
        "hw_accel_disabled": '"DisableHardwareAcceleration"=dword:00000001' in content,
        "msptls_msi_registered": "DCACC5CDCA7A3DF4F90749455BED1516" in sys_content,
        "font_smoothing": "FontSmoothingType" in content,
    }
