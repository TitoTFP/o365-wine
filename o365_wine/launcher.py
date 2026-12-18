"""Launch Office 365 applications with seamless Linux-to-Windows path translation."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .config import Config, OFFICE_APPS
from .dlls import find_installed_apps
from .runners import WineRunner, build_wine_env


def linux_to_wine_path(
    arg: str,
    runner: Optional[WineRunner] = None,
    env: Optional[Dict[str, str]] = None,
) -> str:
    """Translate a Linux path to a Wine Windows path (Z:\\...), preserving URLs and flags."""
    if not arg or arg.startswith(("/", "-", "http://", "https://", "ms-")):
        # Note: absolute Linux paths start with '/', so distinguish flags/URLs from paths
        if arg.startswith(("-", "http://", "https://", "ms-")):
            return arg

    # Already a Windows drive path like C:\... or Z:\...
    if len(arg) >= 3 and arg[1] == ":" and arg[2] in ("\\", "/"):
        return arg

    path = Path(arg).expanduser()
    resolved = path.resolve() if path.exists() else (Path.cwd() / path).resolve()

    if runner and runner.winepath_bin and env is not None:
        try:
            proc = subprocess.run(
                [str(runner.winepath_bin), "-w", str(resolved)],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            out = (proc.stdout or "").strip()
            if proc.returncode == 0 and out:
                return out
        except (OSError, subprocess.SubprocessError):
            pass

    return "Z:" + str(resolved).replace("/", "\\")


def launch_app(
    cfg: Config,
    runner: WineRunner,
    app_key: str,
    files: Sequence[str] = (),
    extra_args: Sequence[str] = (),
) -> int:
    """Launch an installed Microsoft Office application inside the Wine prefix."""
    key = app_key.lower()
    if key not in OFFICE_APPS:
        raise ValueError(f"Unknown app '{app_key}'. Choose from: {', '.join(OFFICE_APPS)}")

    installed = find_installed_apps(cfg.prefix_path)
    if key not in installed:
        raise FileNotFoundError(
            f"{OFFICE_APPS[key].name} ({OFFICE_APPS[key].exe}) is not installed in {cfg.prefix_path}. "
            "Run `o365-wine install` first."
        )

    env = build_wine_env(cfg, runner)

    # Heal prefixes upgraded from older o365-wine versions where launching Excel wrote
    # DisableHardwareAcceleration=0 into the shared Office Graphics registry key.
    if cfg.disable_hw_acceleration:
        user_reg = cfg.prefix_path / "user.reg"
        if user_reg.is_file() and '"DisableHardwareAcceleration"=dword:00000000' in user_reg.read_text(
            encoding="utf-8", errors="ignore"
        ):
            subprocess.run(
                [
                    str(runner.wine_bin),
                    "reg",
                    "add",
                    r"HKCU\Software\Microsoft\Office\16.0\Common\Graphics",
                    "/v",
                    "DisableHardwareAcceleration",
                    "/t",
                    "REG_DWORD",
                    "/d",
                    "1",
                    "/f",
                ],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    default_args: List[str] = []
    if key == "word" and not any(a.lower() in ("/q", "/safe") for a in extra_args):
        default_args.append("/q")

    translated_files = [linux_to_wine_path(f, runner=runner, env=env) for f in files]
    cmd: List[str] = [str(runner.wine_bin), str(installed[key]), *default_args, *extra_args, *translated_files]
    proc = subprocess.run(cmd, env=env, check=False)
    return proc.returncode


def launch_exe(
    cfg: Config,
    runner: WineRunner,
    exe: str,
    args: Sequence[str] = (),
) -> int:
    """Run an arbitrary Windows executable inside the Office 365 prefix."""
    env = build_wine_env(cfg, runner)
    cmd = [str(runner.wine_bin), exe, *args]
    proc = subprocess.run(cmd, env=env, check=False)
    return proc.returncode


def launch_tool(cfg: Config, runner: WineRunner, tool: str) -> int:
    """Run a built-in Wine utility (winecfg, regedit, cmd, taskmgr, control) in the prefix."""
    env = build_wine_env(cfg, runner)
    proc = subprocess.run([str(runner.wine_bin), tool], env=env, check=False)
    return proc.returncode
