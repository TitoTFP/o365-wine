"""Wine prefix initialization, winetricks orchestration, and post-update repair."""

from __future__ import annotations

import json
import shutil
import stat
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from . import __version__
from .config import Config
from .dlls import DllSyncResult, sync_click_to_run_dlls
from .registry import apply_registry_patches
from .runners import WineRunner, build_wine_env

WINETRICKS_RAW_URL = (
    "https://raw.githubusercontent.com/Winetricks/winetricks/master/src/winetricks"
)
WINE_GECKO_VERSION = "2.47.4"
WINE_GECKO_BASE_URL = f"https://dl.winehq.org/wine/wine-gecko/{WINE_GECKO_VERSION}"
CABEXTRACT_REQUIRED_VERBS = frozenset({"corefonts", "msxml6", "gdiplus"})


def resolve_winetricks(cache_dir: Path, auto_download: bool = True) -> Optional[Path]:
    """Locate system winetricks or download the standalone script into cache_dir."""
    sys_wt = shutil.which("winetricks")
    if sys_wt:
        return Path(sys_wt)

    cached = cache_dir / "winetricks"
    if cached.is_file():
        return cached

    if not auto_download:
        return None

    cache_dir.mkdir(parents=True, exist_ok=True)
    print(f"Downloading standalone winetricks to {cached} ...")
    part_path = cache_dir / "winetricks.part"
    req = urllib.request.Request(WINETRICKS_RAW_URL, headers={"User-Agent": "o365-wine/0.1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(part_path, "wb") as out:
            shutil.copyfileobj(resp, out)
        part_path.chmod(part_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        part_path.replace(cached)
    except BaseException:
        part_path.unlink(missing_ok=True)
        raise
    return cached


def run_winetricks(
    cfg: Config,
    runner: WineRunner,
    verbs: List[str],
    winetricks_bin: Optional[Path] = None,
    continue_on_error: bool = False,
) -> List[str]:
    """Run winetricks verbs and return the list of verbs that failed (if continue_on_error)."""
    if not verbs:
        return []
    needs_cabextract = any(v in CABEXTRACT_REQUIRED_VERBS for v in verbs)
    if needs_cabextract and not shutil.which("cabextract"):
        raise RuntimeError(
            "cabextract not found on PATH. winetricks requires cabextract to install msxml6, "
            "corefonts, and gdiplus (without msxml6, Office Click-to-Run fails with error 30175-45). "
            "Install it first: `sudo apt install cabextract` (Debian/Ubuntu), "
            "`sudo pacman -S cabextract` (Arch/CachyOS), or `sudo dnf install cabextract` (Fedora)."
        )
    wt = winetricks_bin or resolve_winetricks(cfg.cache_dir, auto_download=True)
    if wt is None:
        raise RuntimeError(
            "winetricks not found. Install winetricks via your package manager or allow download."
        )
    env = build_wine_env(cfg, runner)
    failed: List[str] = []
    if not continue_on_error:
        print(f"Running winetricks: {' '.join(verbs)} ...")
        subprocess.run([str(wt), "-q", *verbs], env=env, check=True)
    else:
        flags = [v for v in verbs if v.startswith("-")]
        pkg_verbs = [v for v in verbs if not v.startswith("-")]
        for verb in pkg_verbs:
            print(f"Running winetricks verb: {verb} ...")
            proc = subprocess.run([str(wt), "-q", *flags, verb], env=env, check=False)
            if proc.returncode != 0:
                print(
                    f"Warning: winetricks verb '{verb}' exited with code {proc.returncode}; continuing."
                )
                failed.append(verb)
    if runner.wineserver_bin:
        subprocess.run([str(runner.wineserver_bin), "-w"], env=env, check=False)
    return failed


def install_wine_gecko(cfg: Config, runner: WineRunner) -> bool:
    """Download and install Wine Gecko (mshtml) so Microsoft 365 OAuth sign-in renders."""
    gecko_dir = cfg.cache_dir / "gecko"
    gecko_dir.mkdir(parents=True, exist_ok=True)
    env = build_wine_env(cfg, runner)

    msis = [f"wine-gecko-{WINE_GECKO_VERSION}-x86_64.msi", f"wine-gecko-{WINE_GECKO_VERSION}-x86.msi"]
    if cfg.arch == "win32" and not runner.is_wow64:
        msis = [f"wine-gecko-{WINE_GECKO_VERSION}-x86.msi"]

    for msi_name in msis:
        msi_path = gecko_dir / msi_name
        if not msi_path.is_file():
            url = f"{WINE_GECKO_BASE_URL}/{msi_name}"
            print(f"Downloading {msi_name} from {url} ...")
            part_path = gecko_dir / f"{msi_name}.part"
            req = urllib.request.Request(url, headers={"User-Agent": f"o365-wine/{__version__}"})
            try:
                with urllib.request.urlopen(req, timeout=180) as resp, open(part_path, "wb") as out:
                    shutil.copyfileobj(resp, out)
                part_path.replace(msi_path)
            except BaseException:
                part_path.unlink(missing_ok=True)
                raise

        print(f"Installing {msi_name} into prefix ...")
        subprocess.run(
            [str(runner.wine_bin), "msiexec", "/i", str(msi_path), "/qn"],
            env=env,
            check=True,
        )

    # Register mshtml.dll so ieframe/urlmon resolves text/html for Microsoft Sign-In
    subprocess.run([str(runner.wine_bin), "regsvr32", "/s", "mshtml.dll"], env=env, check=False)
    if cfg.arch == "win64" or runner.is_wow64:
        subprocess.run(
            [str(runner.wine_bin), "C:\\windows\\syswow64\\regsvr32.exe", "/s", "mshtml.dll"],
            env=env,
            check=False,
        )
    if runner.wineserver_bin:
        subprocess.run([str(runner.wineserver_bin), "-w"], env=env, check=False)
    return True


def write_prefix_state(
    cfg: Config,
    runner: WineRunner,
    winetricks_applied: Optional[bool] = None,
    webview2_installed: Optional[bool] = None,
    gecko_installed: Optional[bool] = None,
) -> Path:
    existing = read_prefix_state(cfg.prefix_path) or {}
    state_file = cfg.prefix_path / ".o365-wine-state.json"
    state = {
        "o365_wine_version": __version__,
        "arch": "win64" if (cfg.arch == "win32" and runner.is_wow64) else cfg.arch,
        "product_id": cfg.product_id,
        "runner_name": runner.name,
        "runner_bin": str(runner.wine_bin),
        "runner_version": runner.version_raw,
        "winetricks_applied": (
            winetricks_applied
            if winetricks_applied is not None
            else bool(existing.get("winetricks_applied", False))
        ),
        "webview2_installed": (
            webview2_installed
            if webview2_installed is not None
            else bool(existing.get("webview2_installed", False))
        ),
        "gecko_installed": (
            gecko_installed
            if gecko_installed is not None
            else bool(existing.get("gecko_installed", False))
        ),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    return state_file


def detect_prefix_arch(prefix_path: Path) -> Optional[str]:
    """Detect the existing Wine prefix architecture from state or system.reg."""
    state = read_prefix_state(prefix_path)
    if state and state.get("arch") in ("win64", "win32"):
        return state["arch"]
    sys_reg = prefix_path / "system.reg"
    if sys_reg.is_file():
        head = sys_reg.read_text(encoding="utf-8", errors="ignore")[:512]
        if "#arch=win64" in head:
            return "win64"
        if "#arch=win32" in head:
            return "win32"
    return None


def read_prefix_state(prefix_path: Path) -> Optional[dict]:
    state_file = prefix_path / ".o365-wine-state.json"
    if not state_file.is_file():
        return None
    try:
        return json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def init_prefix(
    cfg: Config,
    runner: WineRunner,
    skip_winetricks: bool = False,
) -> Path:
    """Initialize and configure an isolated Wine prefix for Office 365."""
    cfg.prefix_path.mkdir(parents=True, exist_ok=True)
    env = build_wine_env(cfg, runner)

    print(f"Initializing Wine prefix ({cfg.arch}) at {cfg.prefix_path} using {runner.name} ...")
    # Suppress interactive Mono/Gecko popups during non-interactive prefix initialization
    boot_env = build_wine_env(cfg, runner, extra={"WINEDLLOVERRIDES": "mscoree,mshtml="})
    boot_cmd = (
        [str(runner.wineboot_bin), "--init"]
        if runner.wineboot_bin
        else [str(runner.wine_bin), "wineboot", "--init"]
    )
    subprocess.run(boot_cmd, env=boot_env, check=True)
    if runner.wineserver_bin:
        subprocess.run([str(runner.wineserver_bin), "-w"], env=boot_env, check=False)

    print("Applying Office 365 compatibility registry patches ...")
    apply_registry_patches(cfg, runner)

    gecko_ok = False
    if cfg.install_gecko:
        try:
            gecko_ok = install_wine_gecko(cfg, runner)
        except Exception as exc:
            print(f"Warning: Wine Gecko installation failed ({exc}); Microsoft sign-in may require manual Gecko install.")

    winetricks_ok = False
    webview2_ok = False
    if not skip_winetricks:
        verbs = list(cfg.winetricks_verbs)
        if cfg.enable_webview2 and "webview2" not in verbs:
            verbs.append("webview2")
        failed = run_winetricks(cfg, runner, verbs, continue_on_error=True)
        if "msxml6" in failed:
            raise RuntimeError(
                "winetricks verb 'msxml6' failed; Office Click-to-Run installation requires native "
                "msxml6 (otherwise OfficeVirtRegistration fails with error 30175-45). "
                "Check network access and that `cabextract` works, then re-run."
            )
        winetricks_ok = len(failed) == 0
        webview2_ok = "webview2" in verbs and "webview2" not in failed
        # Re-apply registry patches so winetricks does not clobber our overrides
        apply_registry_patches(cfg, runner)

    write_prefix_state(
        cfg,
        runner,
        winetricks_applied=winetricks_ok,
        webview2_installed=webview2_ok,
        gecko_installed=gecko_ok,
    )
    return cfg.prefix_path


def repair_prefix(cfg: Config, runner: WineRunner) -> DllSyncResult:
    """Re-apply registry compatibility patches and sync Click-to-Run DLLs."""
    print("Re-applying Office 365 registry compatibility patches ...")
    apply_registry_patches(cfg, runner)
    print("Syncing Click-to-Run DLLs into Office16 ...")
    result = sync_click_to_run_dlls(cfg.prefix_path)
    write_prefix_state(cfg, runner)
    return result
