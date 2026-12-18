"""System diagnostics and compatibility checks (`o365-wine doctor`)."""

from __future__ import annotations

import ctypes.util
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import List

from .config import Config
from .dlls import find_click_to_run_dir, find_installed_apps, find_office16_dir
from .prefix import read_prefix_state, resolve_winetricks
from .registry import inspect_registry_patches
from .runners import detect_runners, select_runner


@dataclass
class CheckResult:
    name: str
    status: str  # OK, WARN, FAIL
    detail: str
    fix: str = ""


def _disk_free_gb(path: Path) -> float:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    return usage.free / (1024**3)


def run_doctor(cfg: Config) -> List[CheckResult]:
    results: List[CheckResult] = []

    # 1. Wine runner check
    runners = detect_runners(cfg.runners_dir)
    selected = select_runner(cfg, runners=runners)
    if selected is None:
        results.append(
            CheckResult(
                name="Wine runner",
                status="FAIL",
                detail="No Wine, GE-Proton, or Soda runner found.",
                fix="Run `o365-wine runner install wine-wow64` or install WineHQ (>= 9.0).",
            )
        )
    elif not selected.is_modern:
        results.append(
            CheckResult(
                name="Wine runner",
                status="WARN",
                detail=f"{selected.name} ({selected.version_raw or 'unknown'}) is older than Wine 9.0.",
                fix="Office 365 works best on Wine 10+/WoW64. Run `o365-wine runner install wine-wow64`.",
            )
        )
    else:
        results.append(
            CheckResult(
                name="Wine runner",
                status="OK",
                detail=f"{selected.name} ({selected.version_raw or selected.kind}) at {selected.wine_bin}",
            )
        )

    # 2. winetricks
    wt = resolve_winetricks(cfg.cache_dir, auto_download=False)
    if wt:
        results.append(CheckResult("winetricks", "OK", f"Found at {wt}"))
    else:
        results.append(
            CheckResult(
                "winetricks",
                "WARN",
                "Not installed globally (o365-wine will auto-download standalone winetricks during init).",
                fix="Optionally install via your distro package manager (e.g. `sudo apt install winetricks`).",
            )
        )

    # 3. cabextract
    cab = shutil.which("cabextract")
    if cab:
        results.append(CheckResult("cabextract", "OK", f"Found at {cab}"))
    else:
        results.append(
            CheckResult(
                "cabextract",
                "FAIL",
                "Not found (required by winetricks msxml6/corefonts/gdiplus; Office install fails with 30175-45 without it).",
                fix="Install `cabextract` (e.g. `sudo apt install cabextract`, `sudo pacman -S cabextract`, or `sudo dnf install cabextract`).",
            )
        )

    # 4. ntlm_auth (winbind)
    ntlm = shutil.which("ntlm_auth")
    if ntlm:
        results.append(CheckResult("ntlm_auth (winbind)", "OK", f"Found at {ntlm}"))
    else:
        results.append(
            CheckResult(
                "ntlm_auth (winbind)",
                "WARN",
                "Not found (Microsoft 365 sign-in / NTLM auth may fail without winbind).",
                fix="Install `winbind` (e.g. `sudo apt install winbind` or `sudo pacman -S samba`).",
            )
        )

    # 5. Native libraries (gnutls, freetype, fontconfig)
    missing_libs = [
        lib for lib in ("gnutls", "freetype", "fontconfig") if not ctypes.util.find_library(lib)
    ]
    if not missing_libs:
        results.append(
            CheckResult("System libraries", "OK", "gnutls, freetype, and fontconfig detected.")
        )
    else:
        results.append(
            CheckResult(
                "System libraries",
                "WARN",
                f"Missing shared libraries: {', '.join(missing_libs)}",
                fix="Install libgnutls, libfreetype, and fontconfig for TLS sign-in and crisp Office fonts.",
            )
        )

    # 6. Disk space
    free_gb = _disk_free_gb(cfg.prefix_path)
    if free_gb >= 6.0:
        results.append(
            CheckResult("Disk space", "OK", f"{free_gb:.1f} GB free at {cfg.prefix_path.parent}")
        )
    else:
        results.append(
            CheckResult(
                "Disk space",
                "WARN",
                f"Only {free_gb:.1f} GB free (Office 365 + cache needs ~6 GB).",
                fix="Free up disk space or set O365_PREFIX to a larger partition.",
            )
        )

    # 7. Prefix & Office installation state
    if not cfg.prefix_path.is_dir():
        results.append(
            CheckResult(
                "Office prefix",
                "WARN",
                f"Prefix not initialized yet ({cfg.prefix_path}).",
                fix="Run `o365-wine init` or `o365-wine install`.",
            )
        )
    else:
        state = read_prefix_state(cfg.prefix_path)
        patches = inspect_registry_patches(cfg.prefix_path)
        applied_count = sum(1 for v in patches.values() if v)
        results.append(
            CheckResult(
                "Office prefix",
                "OK" if applied_count >= 3 else "WARN",
                f"Initialized at {cfg.prefix_path} ({applied_count}/{len(patches)} registry patches active"
                + (f", runner={state.get('runner_name')}" if state else "")
                + ").",
                fix="" if applied_count >= 3 else "Run `o365-wine repair` to apply compatibility patches.",
            )
        )

        installed = find_installed_apps(cfg.prefix_path)
        if installed:
            results.append(
                CheckResult(
                    "Installed Office apps",
                    "OK",
                    ", ".join(sorted(installed.keys())),
                )
            )
        else:
            office_dir = find_office16_dir(cfg.prefix_path)
            c2r_dir = find_click_to_run_dir(cfg.prefix_path)
            detail = "No Office 365 executables found yet."
            if office_dir or c2r_dir:
                detail = "Partial Office directory found, but executables are missing."
            results.append(
                CheckResult(
                    "Installed Office apps",
                    "WARN",
                    detail,
                    fix="Run `o365-wine install` to download and install Microsoft 365.",
                )
            )

    return results
