"""Click-to-Run DLL shim and Office binary discovery inside a Wine prefix."""

from __future__ import annotations

import filecmp
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .config import OFFICE_APPS

CLICK_TO_RUN_DLLS: tuple[str, ...] = (
    "AppvIsvSubsystems64.dll",
    "AppvIsvStream64.dll",
    "C2R64.dll",
    "AppvIsvSubsystems32.dll",
    "AppvIsvStream32.dll",
    "C2R32.dll",
)


@dataclass
class DllSyncResult:
    source_dir: Optional[Path]
    target_dir: Optional[Path]
    copied: List[str]
    unchanged: List[str]
    missing: List[str]


def _program_files_dirs(prefix_path: Path) -> List[Path]:
    drive_c = prefix_path / "drive_c"
    return [
        drive_c / "Program Files",
        drive_c / "Program Files (x86)",
    ]


def find_click_to_run_dir(prefix_path: Path) -> Optional[Path]:
    for pf in _program_files_dirs(prefix_path):
        candidate = pf / "Common Files" / "Microsoft Shared" / "ClickToRun"
        if candidate.is_dir():
            return candidate
    return None


def find_office16_dir(prefix_path: Path) -> Optional[Path]:
    for pf in _program_files_dirs(prefix_path):
        for rel in (
            Path("Microsoft Office/root/Office16"),
            Path("Microsoft Office/Office16"),
        ):
            candidate = pf / rel
            if candidate.is_dir():
                return candidate
    return None


def find_installed_apps(prefix_path: Path) -> Dict[str, Path]:
    """Return mapping of app key (e.g. 'word') -> executable path inside the prefix."""
    office_dir = find_office16_dir(prefix_path)
    if office_dir is None:
        return {}

    installed: Dict[str, Path] = {}
    for key, app in OFFICE_APPS.items():
        exe_path = office_dir / app.exe
        if exe_path.is_file():
            installed[key] = exe_path
    return installed


def sync_click_to_run_dlls(prefix_path: Path) -> DllSyncResult:
    """Copy Click-to-Run DLLs next to Office16 binaries to prevent Wine startup failures."""
    src_dir = find_click_to_run_dir(prefix_path)
    dst_dir = find_office16_dir(prefix_path)

    if src_dir is None or dst_dir is None:
        return DllSyncResult(
            source_dir=src_dir,
            target_dir=dst_dir,
            copied=[],
            unchanged=[],
            missing=list(CLICK_TO_RUN_DLLS),
        )

    copied: List[str] = []
    unchanged: List[str] = []
    missing: List[str] = []

    for dll in CLICK_TO_RUN_DLLS:
        src = src_dir / dll
        dst = dst_dir / dll
        if not src.is_file():
            missing.append(dll)
            continue
        if dst.is_file() and filecmp.cmp(src, dst, shallow=False):
            unchanged.append(dll)
            continue
        fd, tmp_name = tempfile.mkstemp(dir=dst_dir, prefix=f".{dll}.", suffix=".tmp")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            shutil.copy2(src, tmp_path)
            os.replace(tmp_path, dst)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        copied.append(dll)

    return DllSyncResult(
        source_dir=src_dir,
        target_dir=dst_dir,
        copied=copied,
        unchanged=unchanged,
        missing=missing,
    )
