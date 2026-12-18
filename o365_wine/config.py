"""Configuration, XDG paths, and Office 365 application metadata."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional


@dataclass(frozen=True)
class OfficeApp:
    key: str
    name: str
    exe: str
    generic_name: str
    comment: str
    icon: str
    categories: str
    mime_types: tuple[str, ...]


OFFICE_APPS: Dict[str, OfficeApp] = {
    "word": OfficeApp(
        key="word",
        name="Microsoft Word",
        exe="WINWORD.EXE",
        generic_name="Word Processor",
        comment="Create and edit Word documents via o365-wine",
        icon="word",
        categories="Office;WordProcessor;",
        mime_types=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/msword",
            "application/vnd.ms-word.document.macroEnabled.12",
            "application/rtf",
        ),
    ),
    "excel": OfficeApp(
        key="excel",
        name="Microsoft Excel",
        exe="EXCEL.EXE",
        generic_name="Spreadsheet",
        comment="Create and edit Excel spreadsheets via o365-wine",
        icon="excel",
        categories="Office;Spreadsheet;",
        mime_types=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.ms-excel",
            "application/vnd.ms-excel.sheet.macroEnabled.12",
            "text/csv",
        ),
    ),
    "powerpoint": OfficeApp(
        key="powerpoint",
        name="Microsoft PowerPoint",
        exe="POWERPNT.EXE",
        generic_name="Presentation",
        comment="Create and edit PowerPoint presentations via o365-wine",
        icon="powerpoint",
        categories="Office;Presentation;",
        mime_types=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/vnd.ms-powerpoint",
            "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
        ),
    ),
    "onenote": OfficeApp(
        key="onenote",
        name="Microsoft OneNote",
        exe="ONENOTE.EXE",
        generic_name="Note Taking",
        comment="Take notes with OneNote via o365-wine",
        icon="onenote",
        categories="Office;",
        mime_types=("application/onenote",),
    ),
    "outlook": OfficeApp(
        key="outlook",
        name="Microsoft Outlook",
        exe="OUTLOOK.EXE",
        generic_name="Email Client",
        comment="Microsoft Outlook via o365-wine (experimental)",
        icon="word",
        categories="Office;Email;",
        mime_types=(),
    ),
}

PRODUCT_PRESETS: Dict[str, str] = {
    "O365HomePremRetail": "Microsoft 365 Personal / Family",
    "O365ProPlusRetail": "Microsoft 365 Apps for Enterprise",
    "O365BusinessRetail": "Microsoft 365 Apps for Business",
    "Home2024Retail": "Office Home 2024 (Retail Account License)",
}

DEFAULT_EXCLUDED_APPS: List[str] = [
    "Access",
    "Bing",
    "Groove",
    "Lync",
    "OneDrive",
    "Outlook",
    "Publisher",
    "Teams",
]

DEFAULT_WINETRICKS_VERBS: List[str] = [
    "corefonts",
    "msxml6",
    "gdiplus",
]


def xdg_data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def xdg_config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def xdg_cache_home() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))


@dataclass
class Config:
    prefix: str = field(
        default_factory=lambda: str(xdg_data_home() / "o365-wine" / "prefixes" / "default")
    )
    runner: Optional[str] = None
    arch: str = "win64"
    product_id: str = "O365HomePremRetail"
    language: str = "en-us"
    channel: str = "Current"
    office_version: Optional[str] = None
    shared_computer_licensing: bool = False
    disable_hw_acceleration: bool = True
    disable_direct2d: bool = False
    disable_wam: bool = True
    install_gecko: bool = True
    max_gl_version: Optional[int] = None
    enable_webview2: bool = False
    winetricks_verbs: List[str] = field(default_factory=lambda: list(DEFAULT_WINETRICKS_VERBS))
    excluded_apps: List[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_APPS))

    @property
    def prefix_path(self) -> Path:
        return Path(self.prefix).expanduser()

    @property
    def data_dir(self) -> Path:
        return xdg_data_home() / "o365-wine"

    @property
    def cache_dir(self) -> Path:
        return xdg_cache_home() / "o365-wine"

    @property
    def runners_dir(self) -> Path:
        return self.data_dir / "runners"

    @property
    def odt_dir(self) -> Path:
        return self.cache_dir / "odt"

    @property
    def office_arch_bits(self) -> str:
        return "32" if self.arch == "win32" else "64"


def config_file_path() -> Path:
    return xdg_config_home() / "o365-wine" / "config.json"


def load_config(path: Optional[Path] = None) -> Config:
    cfg_path = path or config_file_path()
    data: dict = {}
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}

    valid_fields = {f.name for f in Config.__dataclass_fields__.values()}
    filtered = {k: v for k, v in data.items() if k in valid_fields}
    cfg = Config(**filtered)

    # Environment variable overrides
    if env_prefix := os.environ.get("O365_PREFIX"):
        cfg.prefix = env_prefix
    if env_runner := os.environ.get("O365_RUNNER"):
        cfg.runner = env_runner
    if env_arch := os.environ.get("O365_ARCH"):
        if env_arch in ("win64", "win32"):
            cfg.arch = env_arch
    if env_product := os.environ.get("O365_PRODUCT"):
        cfg.product_id = env_product
    if env_lang := os.environ.get("O365_LANG"):
        cfg.language = env_lang
    if env_channel := os.environ.get("O365_CHANNEL"):
        cfg.channel = env_channel
    if env_ver := os.environ.get("O365_VERSION"):
        cfg.office_version = env_ver
    if os.environ.get("O365_SCA") in ("1", "true", "TRUE", "yes"):
        cfg.shared_computer_licensing = True
    if os.environ.get("O365_WEBVIEW2") in ("1", "true", "TRUE", "yes"):
        cfg.enable_webview2 = True
    if env_tricks := os.environ.get("O365_WINETRICKS"):
        cfg.winetricks_verbs = env_tricks.split()

    return cfg


def save_config(cfg: Config, path: Optional[Path] = None) -> Path:
    cfg_path = path or config_file_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(asdict(cfg), indent=2) + "\n", encoding="utf-8")
    return cfg_path
