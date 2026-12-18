"""Windows Registry compatibility patches for Microsoft Office 365 under Wine."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from .config import Config, PRODUCT_PRESETS
from .runners import WineRunner, build_wine_env

# Bundled Office 365 Click-to-Run spellchecker lexicons in Office16\PROOF\.
# Under Wine, Click-to-Run's virtualized MSI component table (vreg.dat) is not
# registered into HKLM\Software\Classes\Installer\Components, so Word falls back
# to HKCU\Software\Microsoft\Shared Tools\Proofing Tools\1.0\Override\<lang>
# (reading DLL64/LEX64 on 64-bit Office and DLL/LEX on 32-bit Office).
PROOFING_LEXICONS: tuple[tuple[str, str], ...] = (
    ("en-US", "MSSP7EN.LEX"),
    ("es-ES", "MSSP7ES.LEX"),
    ("fr-FR", "MSSP7FR.LEX"),
)


def _detect_installed_proofing(
    prefix_path: Path,
    arch: str = "win64",
) -> Optional[tuple[str, bool, List[tuple[str, str]]]]:
    """Return (program_files_name, is_32bit, installed_lexicons) if Office proofing files exist."""
    is_32 = arch in ("win32", "32")
    pf_candidates = (
        ("Program Files (x86)", "Program Files")
        if is_32
        else ("Program Files", "Program Files (x86)")
    )
    for candidate_pf in pf_candidates:
        proof_dir = prefix_path / "drive_c" / candidate_pf / "Microsoft Office" / "root" / "Office16" / "PROOF"
        if not proof_dir.is_dir() or not (proof_dir / "msspell7.dll").is_file():
            continue
        lexicons = [
            (lang, lex)
            for lang, lex in PROOFING_LEXICONS
            if (proof_dir / lex).is_file()
        ]
        if lexicons:
            return candidate_pf, candidate_pf == "Program Files (x86)", lexicons
    return None


def _proofing_override_lines(cfg: Config) -> List[str]:
    detected = _detect_installed_proofing(cfg.prefix_path, cfg.arch)
    if detected is None:
        return []
    pf_name, is_32, lexicons = detected

    proof_dir_win = f"C:\\\\{pf_name}\\\\Microsoft Office\\\\root\\\\Office16\\\\PROOF"
    dll_win = f"{proof_dir_win}\\\\msspell7.dll"

    lines: List[str] = [
        "; Register bundled Office 365 Click-to-Run spellcheckers so Word enables proofing without Missing Proofing Tools banner",
    ]
    for lang, lex in lexicons:
        lex_win = f"{proof_dir_win}\\\\{lex}"
        lines.append(
            f"[HKEY_CURRENT_USER\\Software\\Microsoft\\Shared Tools\\Proofing Tools\\1.0\\Override\\{lang}]"
        )
        lines.append(f'"DLL"="{dll_win}"')
        lines.append(f'"LEX"="{lex_win}"')
        if not is_32:
            lines.append(f'"DLL64"="{dll_win}"')
            lines.append(f'"LEX64"="{lex_win}"')
        lines.append("")
    return lines


def generate_proofing_registry(cfg: Config) -> Optional[str]:
    """Generate a standalone .reg patch registering bundled Office 365 proofing tools."""
    body = _proofing_override_lines(cfg)
    if not body:
        return None
    return "\n".join(["Windows Registry Editor Version 5.00", "", *body])


def has_complete_proofing_overrides(
    prefix_path: Path,
    user_reg_text: str,
    arch: str = "win64",
) -> bool:
    """Return True if every installed proofing lexicon has its required Override values in user.reg."""
    detected = _detect_installed_proofing(prefix_path, arch)
    if detected is None:
        return True
    _pf_name, is_32, lexicons = detected
    required_values = ("\"dll\"=", "\"lex\"=") if is_32 else ("\"dll\"=", "\"lex\"=", "\"dll64\"=", "\"lex64\"=")

    sections: Dict[str, str] = {}
    current_key: Optional[str] = None
    current_lines: List[str] = []
    for raw_line in user_reg_text.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("[") and "]" in stripped:
            if current_key is not None:
                sections[current_key] = "\n".join(current_lines).lower()
            header = stripped[1 : stripped.index("]")].replace("\\\\", "\\").lower()
            current_key = header
            current_lines = []
        elif current_key is not None:
            current_lines.append(stripped)
    if current_key is not None:
        sections[current_key] = "\n".join(current_lines).lower()

    for lang, _lex in lexicons:
        suffix = f"software\\microsoft\\shared tools\\proofing tools\\1.0\\override\\{lang.lower()}"
        body = next((val for key, val in sections.items() if key.endswith(suffix)), None)
        if body is None or not all(req in body for req in required_values):
            return False
    return True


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
            *_proofing_override_lines(cfg),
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
    installed_proofing = _detect_installed_proofing(prefix_path)
    if not user_reg.is_file():
        result = {
            "wam_disabled": False,
            "oneauth_broker_disabled": False,
            "dll_overrides": False,
            "vnext_licensing": False,
            "hw_accel_disabled": False,
            "msptls_msi_registered": "DCACC5CDCA7A3DF4F90749455BED1516" in sys_content,
            "font_smoothing": False,
        }
        if installed_proofing is not None:
            result["proofing_tools"] = False
        return result

    content = user_reg.read_text(encoding="utf-8", errors="ignore")
    result = {
        "wam_disabled": "DisableAADWAM" in content and "DisableMSAWAM" in content,
        "oneauth_broker_disabled": "DisableBrokerForOneAuth" in content,
        "dll_overrides": '"riched20"="native,builtin"' in content,
        "vnext_licensing": "LicensingNext" in content,
        "hw_accel_disabled": '"DisableHardwareAcceleration"=dword:00000001' in content,
        "msptls_msi_registered": "DCACC5CDCA7A3DF4F90749455BED1516" in sys_content,
        "font_smoothing": "FontSmoothingType" in content,
    }
    if installed_proofing is not None:
        result["proofing_tools"] = has_complete_proofing_overrides(prefix_path, content)
    return result
