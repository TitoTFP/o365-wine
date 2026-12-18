"""Office Deployment Tool (ODT) configuration and Microsoft 365 installation flow."""

from __future__ import annotations

import re
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape

from .config import Config
from .dlls import DllSyncResult, sync_click_to_run_dlls
from .registry import apply_registry_patches
from .runners import WineRunner, build_wine_env

ODT_DOWNLOAD_PAGE = "https://www.microsoft.com/en-us/download/details.aspx?id=49117"
ODT_URL_REGEX = re.compile(
    r"https://download\.microsoft\.com/download/[^\"'<>]+officedeploymenttool[^\"'<>]+\.exe",
    re.IGNORECASE,
)


def generate_odt_config(cfg: Config) -> str:
    """Generate a Microsoft Office Deployment Tool configuration.xml."""
    version_attr = f' Version="{escape(cfg.office_version)}"' if cfg.office_version else ""
    excluded_lines = "\n".join(
        f'      <ExcludeApp ID="{escape(app)}" />' for app in cfg.excluded_apps
    )
    excluded_block = f"\n{excluded_lines}" if excluded_lines else ""

    sca_value = "1" if cfg.shared_computer_licensing else "0"

    return (
        "<Configuration>\n"
        f'  <Add OfficeClientEdition="{escape(cfg.office_arch_bits)}" '
        f'Channel="{escape(cfg.channel)}"{version_attr}>\n'
        f'    <Product ID="{escape(cfg.product_id)}">\n'
        f'      <Language ID="{escape(cfg.language)}" />{excluded_block}\n'
        "    </Product>\n"
        "  </Add>\n"
        '  <Updates Enabled="FALSE" />\n'
        '  <Display Level="Full" AcceptEULA="TRUE" />\n'
        f'  <Property Name="SharedComputerLicensing" Value="{sca_value}" />\n'
        '  <Property Name="FORCEAPPSHUTDOWN" Value="FALSE" />\n'
        '  <Property Name="PinIconsToTaskbar" Value="FALSE" />\n'
        "</Configuration>\n"
    )


def resolve_odt_download_url() -> str:
    """Resolve the latest official Microsoft Office Deployment Tool .exe URL."""
    req = urllib.request.Request(
        ODT_DOWNLOAD_PAGE,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            )
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    match = ODT_URL_REGEX.search(html)
    if not match:
        raise RuntimeError(
            "Could not resolve the Office Deployment Tool download URL from Microsoft. "
            "Download it manually from https://www.microsoft.com/en-us/download/details.aspx?id=49117 "
            "and pass --installer /path/to/officedeploymenttool.exe"
        )
    return match.group(0)


def download_and_extract_odt(
    cfg: Config,
    runner: WineRunner,
    odt_exe_override: Optional[Path] = None,
) -> Path:
    """Obtain ODT setup.exe inside cfg.odt_dir."""
    cfg.odt_dir.mkdir(parents=True, exist_ok=True)
    setup_exe = cfg.odt_dir / "setup.exe"
    if setup_exe.is_file() and odt_exe_override is None:
        return setup_exe

    if odt_exe_override is not None:
        odt_archive = odt_exe_override.expanduser().resolve()
        if not odt_archive.is_file():
            raise FileNotFoundError(f"Installer not found: {odt_archive}")
        if odt_archive.name.lower() == "setup.exe":
            shutil.copy2(odt_archive, setup_exe)
            return setup_exe
    else:
        url = resolve_odt_download_url()
        odt_archive = cfg.odt_dir / "officedeploymenttool.exe"
        part_path = cfg.odt_dir / "officedeploymenttool.exe.part"
        print(f"Downloading Office Deployment Tool from {url} ...")
        req = urllib.request.Request(url, headers={"User-Agent": "o365-wine/0.1.0"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp, open(part_path, "wb") as out:
                shutil.copyfileobj(resp, out)
            part_path.replace(odt_archive)
        except BaseException:
            part_path.unlink(missing_ok=True)
            raise

    # Try cabextract first (fastest, pure Linux), fallback to Wine self-extraction
    cabextract = shutil.which("cabextract")
    if cabextract:
        print(f"Extracting ODT with cabextract into {cfg.odt_dir} ...")
        subprocess.run(
            [cabextract, "-q", "-d", str(cfg.odt_dir), str(odt_archive)],
            check=False,
        )

    if not setup_exe.is_file():
        print("Extracting ODT via Wine ...")
        env = build_wine_env(cfg, runner)
        win_dir = "Z:" + str(cfg.odt_dir.resolve()).replace("/", "\\")
        subprocess.run(
            [str(runner.wine_bin), str(odt_archive), f"/extract:{win_dir}", "/quiet"],
            env=env,
            check=True,
        )
        if runner.wineserver_bin:
            subprocess.run([str(runner.wineserver_bin), "-w"], env=env, check=False)

    if not setup_exe.is_file():
        raise RuntimeError(
            f"Failed to extract setup.exe from {odt_archive} into {cfg.odt_dir}."
        )
    return setup_exe


def install_office_odt(
    cfg: Config,
    runner: WineRunner,
    installer_override: Optional[Path] = None,
    download_only: bool = False,
) -> DllSyncResult:
    """Download and install Microsoft Office 365 using ODT inside the Wine prefix."""
    env = build_wine_env(cfg, runner)

    # If the user supplied a non-ODT standalone OfficeSetup.exe, run it directly
    if (
        installer_override is not None
        and "officedeploymenttool" not in installer_override.name.lower()
        and installer_override.name.lower() != "setup.exe"
    ):
        if download_only:
            raise ValueError(
                "--download-only is only supported with the Office Deployment Tool (ODT), "
                "not a standalone installer executable."
            )
        inst = installer_override.expanduser().resolve()
        if not inst.is_file():
            raise FileNotFoundError(f"Installer not found: {inst}")
        print(f"Running standalone installer {inst} inside prefix ...")
        subprocess.run([str(runner.wine_bin), str(inst)], env=env, check=True)
    else:
        setup_exe = download_and_extract_odt(cfg, runner, odt_exe_override=installer_override)
        config_xml = cfg.odt_dir / "configuration.xml"
        config_xml.write_text(generate_odt_config(cfg), encoding="utf-8")

        print(f"Downloading Office 365 ({cfg.product_id}, {cfg.language}, {cfg.office_arch_bits}-bit) ...")
        print("This downloads several GB into the cache and may appear quiet for several minutes.")
        subprocess.run(
            [str(runner.wine_bin), str(setup_exe), "/download", str(config_xml)],
            cwd=str(cfg.odt_dir),
            env=env,
            check=True,
        )
        if download_only:
            return DllSyncResult(None, None, [], [], [])

        print("Running Office 365 Click-to-Run installation inside Wine prefix ...")
        print("Leave the installer window open; it may pause for stretches during installation.")
        subprocess.run(
            [str(runner.wine_bin), str(setup_exe), "/configure", str(config_xml)],
            cwd=str(cfg.odt_dir),
            env=env,
            check=True,
        )

    if runner.wineserver_bin:
        subprocess.run([str(runner.wineserver_bin), "-w"], env=env, check=False)

    print("Applying post-install registry patches and Click-to-Run DLL shim ...")
    apply_registry_patches(cfg, runner)
    return sync_click_to_run_dlls(cfg.prefix_path)
