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


def find_office_riched20(prefix_path: Path) -> Optional[Path]:
    """Locate Office 365's bundled native RICHED20.DLL inside the Click-to-Run VFS."""
    for pf in _program_files_dirs(prefix_path):
        for rel in (
            Path("Microsoft Office/root/vfs/ProgramFilesCommonX64/Microsoft Shared/Office16/RICHED20.DLL"),
            Path("Microsoft Office/root/vfs/ProgramFilesCommonX86/Microsoft Shared/Office16/RICHED20.DLL"),
        ):
            candidate = pf / rel
            if candidate.is_file():
                return candidate
    return None


def sync_click_to_run_dlls(prefix_path: Path) -> DllSyncResult:
    """Copy Click-to-Run DLLs (and bundled RICHED20.DLL) next to Office16 binaries."""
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
        if not dst.is_symlink() and dst.is_file() and filecmp.cmp(src, dst, shallow=False):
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

    riched_src = find_office_riched20(prefix_path)
    if riched_src is not None:
        riched_dst = dst_dir / "RICHED20.DLL"
        if not riched_dst.is_symlink() and riched_dst.is_file() and filecmp.cmp(riched_src, riched_dst, shallow=False):
            unchanged.append("RICHED20.DLL")
        else:
            if riched_dst.is_symlink():
                riched_dst.unlink()
            shutil.copy2(riched_src, riched_dst)
            copied.append("RICHED20.DLL")

        windows_dir = prefix_path / "drive_c" / "windows"
        is_x86_riched = "ProgramFilesCommonX86" in riched_src.parts
        if is_x86_riched and (windows_dir / "syswow64").is_dir():
            sys_target_dir = windows_dir / "syswow64"
        else:
            sys_target_dir = windows_dir / "system32"
        if sys_target_dir.is_dir():
            sys_riched = sys_target_dir / "riched20.dll"
            if not (not sys_riched.is_symlink() and sys_riched.is_file() and filecmp.cmp(riched_src, sys_riched, shallow=False)):
                if sys_riched.is_symlink():
                    sys_riched.unlink()
                shutil.copy2(riched_src, sys_riched)

    # Mirror Click-to-Run VFS Common Files into C:\Program Files\Common Files\Microsoft Shared
    for pf in _program_files_dirs(prefix_path):
        vfs_common = pf / "Microsoft Office" / "root" / "vfs" / "ProgramFilesCommonX64" / "Microsoft Shared"
        if not vfs_common.is_dir():
            vfs_common = pf / "Microsoft Office" / "root" / "vfs" / "ProgramFilesCommonX86" / "Microsoft Shared"
        if not vfs_common.is_dir():
            continue
        target_common = pf / "Common Files" / "Microsoft Shared"
        target_common.mkdir(parents=True, exist_ok=True)
        for sub in ("Office16", "THEMES16", "VBA", "TEXTCONV", "PROOF"):
            src_sub = vfs_common / sub
            dst_sub = target_common / sub
            if src_sub.is_dir() and not dst_sub.exists() and not dst_sub.is_symlink():
                dst_sub.symlink_to(src_sub)

    return DllSyncResult(
        source_dir=src_dir,
        target_dir=dst_dir,
        copied=copied,
        unchanged=unchanged,
        missing=missing,
    )
