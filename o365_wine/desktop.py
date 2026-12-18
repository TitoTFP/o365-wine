"""Linux desktop integration (.desktop files, SVG icons, MIME defaults, CLI shims)."""

from __future__ import annotations

import shutil
import stat
import subprocess
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from .config import OFFICE_APPS, OfficeApp, xdg_data_home

DEFAULT_DESKTOP_APPS = ("word", "excel", "powerpoint", "onenote")


def _icons_source_dir() -> Path:
    return Path(__file__).resolve().parent / "icons"


def render_desktop_entry(app: OfficeApp, cli_bin: str) -> str:
    mime_line = f"MimeType={';'.join(app.mime_types)};\n" if app.mime_types else ""
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={app.name}\n"
        f"GenericName={app.generic_name}\n"
        f"Comment={app.comment}\n"
        f"Exec={cli_bin} run {app.key} %F\n"
        f"Icon=o365-wine-{app.icon}\n"
        "Terminal=false\n"
        f"Categories={app.categories}\n"
        f"{mime_line}"
        f"StartupWMClass={app.exe}\n"
    )


def install_desktop_entries(
    cli_bin: str = "o365-wine",
    apps: Optional[Iterable[str]] = None,
    set_defaults: bool = False,
    apps_dir: Optional[Path] = None,
    icons_dir: Optional[Path] = None,
    bin_dir: Optional[Path] = None,
) -> Dict[str, List[Path]]:
    """Install .desktop launchers, icons, and optional convenience commands."""
    target_apps = list(apps) if apps is not None else list(DEFAULT_DESKTOP_APPS)
    data_home = xdg_data_home()
    desktop_dir = apps_dir or (data_home / "applications")
    icon_target_dir = icons_dir or (data_home / "icons" / "hicolor" / "scalable" / "apps")
    shims_dir = bin_dir or (Path.home() / ".local" / "bin")

    desktop_dir.mkdir(parents=True, exist_ok=True)
    icon_target_dir.mkdir(parents=True, exist_ok=True)
    shims_dir.mkdir(parents=True, exist_ok=True)

    created_desktop: List[Path] = []
    created_icons: List[Path] = []
    created_shims: List[Path] = []
    src_icons = _icons_source_dir()

    for key in target_apps:
        if key not in OFFICE_APPS:
            continue
        app = OFFICE_APPS[key]

        # Copy SVG icon
        src_svg = src_icons / f"{app.icon}.svg"
        if src_svg.is_file():
            dst_svg = icon_target_dir / f"o365-wine-{app.icon}.svg"
            shutil.copy2(src_svg, dst_svg)
            created_icons.append(dst_svg)

        # Write .desktop entry
        desktop_file = desktop_dir / f"o365-wine-{app.key}.desktop"
        desktop_file.write_text(render_desktop_entry(app, cli_bin), encoding="utf-8")
        created_desktop.append(desktop_file)

        # Write convenience shim (e.g. ~/.local/bin/o365-word)
        shim = shims_dir / f"o365-{app.key}"
        shim.write_text(
            f'#!/usr/bin/env bash\nexec "{cli_bin}" run {app.key} "$@"\n',
            encoding="utf-8",
        )
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        created_shims.append(shim)

        if set_defaults and app.mime_types and shutil.which("xdg-mime"):
            for mime in app.mime_types:
                subprocess.run(
                    ["xdg-mime", "default", desktop_file.name, mime],
                    check=False,
                )

    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(desktop_dir)], check=False)

    return {
        "desktop": created_desktop,
        "icons": created_icons,
        "shims": created_shims,
    }


def uninstall_desktop_entries(
    apps_dir: Optional[Path] = None,
    icons_dir: Optional[Path] = None,
    bin_dir: Optional[Path] = None,
) -> List[Path]:
    """Remove all o365-wine .desktop files, icons, and convenience shims."""
    data_home = xdg_data_home()
    desktop_dir = apps_dir or (data_home / "applications")
    icon_target_dir = icons_dir or (data_home / "icons" / "hicolor" / "scalable" / "apps")
    shims_dir = bin_dir or (Path.home() / ".local" / "bin")

    removed: List[Path] = []
    for key, app in OFFICE_APPS.items():
        for path in (
            desktop_dir / f"o365-wine-{key}.desktop",
            icon_target_dir / f"o365-wine-{app.icon}.svg",
            shims_dir / f"o365-{key}",
        ):
            if path.is_file():
                path.unlink()
                removed.append(path)

    if shutil.which("update-desktop-database") and desktop_dir.is_dir():
        subprocess.run(["update-desktop-database", str(desktop_dir)], check=False)

    return removed
