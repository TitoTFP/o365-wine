"""Launch Office 365 applications with seamless Linux-to-Windows path translation."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .config import Config, OFFICE_APPS
from .dlls import find_installed_apps
from .registry import generate_proofing_registry, has_complete_proofing_overrides
from .runners import WineRunner, build_wine_env


def _parse_wmctrl_line(wmctrl_line: str, with_pid: bool = False) -> tuple[Optional[int], str]:
    """Parse a `wmctrl -l` or `wmctrl -lp` line into (pid, title)."""
    if with_pid:
        parts = wmctrl_line.strip().split(None, 4)
        if len(parts) == 5:
            try:
                pid = int(parts[2])
            except ValueError:
                pid = None
            return pid, parts[4].strip()
    parts = wmctrl_line.strip().split(None, 3)
    title = parts[3].strip() if len(parts) == 4 else wmctrl_line.strip()
    return None, title


def _is_powerpoint_main_window_title(wmctrl_line: str, with_pid: bool = False) -> bool:
    """Return True if a `wmctrl` line is PowerPoint's main window (not splash or modal dialog)."""
    _pid, title = _parse_wmctrl_line(wmctrl_line, with_pid=with_pid)
    if not title:
        return False
    return title == "PowerPoint" or (
        title.endswith(" - PowerPoint") and title != "Opening - PowerPoint"
    )


def _powerpoint_pids(prefix_path: Path) -> set[int]:
    """Return the set of Linux PIDs for POWERPNT.EXE processes in this Wine prefix."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return set()
    prefix_bytes = f"WINEPREFIX={prefix_path}".encode("utf-8", errors="ignore")
    pids: set[int] = set()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes()
            if b"powerpnt.exe" not in cmdline.lower():
                continue
            environ = (entry / "environ").read_bytes()
            if prefix_bytes in environ:
                pids.add(int(entry.name))
        except OSError:
            continue
    return pids


def _has_powerpoint_window(env: Dict[str, str], pids: Optional[set[int]] = None) -> Optional[bool]:
    """Return True if a PowerPoint main window is open (matching `pids` when given), False if none, or None if wmctrl is unavailable."""
    wmctrl = shutil.which("wmctrl")
    if not wmctrl or not (env.get("DISPLAY") or os.environ.get("DISPLAY")):
        return None
    try:
        res = subprocess.run(
            [wmctrl, "-lp"],
            env=env,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    for line in (res.stdout or "").splitlines():
        if not _is_powerpoint_main_window_title(line, with_pid=True):
            continue
        pid, _title = _parse_wmctrl_line(line, with_pid=True)
        if pids is not None and pid is not None and pid > 0 and pid not in pids:
            continue
        return True
    return False


def _is_powerpoint_running(prefix_path: Path) -> bool:
    """Return True if a POWERPNT.EXE process is already running in this Wine prefix."""
    return bool(_powerpoint_pids(prefix_path))


def _wait_for_powerpoint_teardown(
    prefix_path: Path,
    env: Dict[str, str],
    timeout: float = 10.0,
) -> bool:
    """Return True if an active PowerPoint instance is running, waiting out any windowless teardown.

    After the user closes PowerPoint, its X11 window disappears immediately while POWERPNT.EXE
    stays in /proc for ~2-3s flushing state. Reopening a .pptx during that window would mistake
    the exiting process for a live instance and cold-start with a file argument (0x1e10a420 crash).
    """
    pids = _powerpoint_pids(prefix_path)
    if not pids:
        return False
    has_win = _has_powerpoint_window(env, pids=pids)
    if has_win is not False:
        return True

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(0.2)
        pids = _powerpoint_pids(prefix_path)
        if not pids:
            return False
        has_win = _has_powerpoint_window(env, pids=pids)
        if has_win is not False:
            return True
    return bool(_powerpoint_pids(prefix_path))


def _wait_for_powerpoint_main_window(
    proc: subprocess.Popen,
    env: Dict[str, str],
    timeout: float = 30.0,
) -> bool:
    """Wait until PowerPoint's main window (past the splash screen) is ready for IPC."""
    wmctrl = shutil.which("wmctrl")
    has_display = bool(env.get("DISPLAY") or os.environ.get("DISPLAY"))
    use_wmctrl = bool(wmctrl and has_display)
    deadline = time.monotonic() + (timeout if use_wmctrl else min(timeout, 15.0))

    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        if use_wmctrl:
            try:
                res = subprocess.run(
                    [wmctrl, "-l"],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                if res.returncode != 0:
                    use_wmctrl = False
                    deadline = min(deadline, time.monotonic() + 15.0)
                    continue
                for line in (res.stdout or "").splitlines():
                    if _is_powerpoint_main_window_title(line):
                        time.sleep(1.0)
                        return proc.poll() is None
            except (OSError, subprocess.SubprocessError):
                use_wmctrl = False
                deadline = min(deadline, time.monotonic() + 15.0)
                continue
        time.sleep(0.5)
    # When wmctrl is available, timing out without seeing the main window means
    # PowerPoint is not confirmed ready yet — do not send IPC that could crash it.
    if use_wmctrl:
        return False
    return proc.poll() is None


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
    user_reg = cfg.prefix_path / "user.reg"
    user_reg_text = user_reg.read_text(encoding="utf-8", errors="ignore") if user_reg.is_file() else ""
    if cfg.disable_hw_acceleration and '"DisableHardwareAcceleration"=dword:00000000' in user_reg_text:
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

    # Heal prefixes upgraded from older o365-wine versions that lack complete Proofing Tools overrides.
    if not has_complete_proofing_overrides(cfg.prefix_path, user_reg_text, cfg.arch):
        proofing_reg = generate_proofing_registry(cfg)
        if proofing_reg:
            reg_path = cfg.prefix_path / "o365-wine-proofing.reg"
            reg_path.write_text(proofing_reg, encoding="utf-8")
            subprocess.run(
                [str(runner.wine_bin), "regedit", "/S", str(reg_path)],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )

    default_args: List[str] = []
    if key == "word" and not any(a.lower() in ("/q", "/safe") for a in extra_args):
        default_args.append("/q")

    translated_files = [linux_to_wine_path(f, runner=runner, env=env) for f in files]

    # PowerPoint 365 crashes with 0x1e10a420 when cold-started directly with a file argument
    # under Wine (leaving Resiliency\StartupItems and triggering Safe Mode on the next launch).
    # Wait out any windowless POWERPNT.EXE teardown from a just-closed instance, then boot
    # PowerPoint cleanly and hand off the file via its native single-instance IPC.
    if key == "powerpoint":
        ppt_running = _wait_for_powerpoint_teardown(cfg.prefix_path, env)
        if (
            translated_files
            and not any(a.lower() == "/safe" for a in extra_args)
            and not ppt_running
        ):
            main_cmd: List[str] = [str(runner.wine_bin), str(installed[key]), *default_args, *extra_args]
            main_proc = subprocess.Popen(main_cmd, env=env)
            if _wait_for_powerpoint_main_window(main_proc, env):
                ipc_cmd: List[str] = [str(runner.wine_bin), str(installed[key]), *translated_files]
                subprocess.run(ipc_cmd, env=env, check=False)
            return main_proc.wait()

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
