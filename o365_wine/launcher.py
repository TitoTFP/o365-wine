"""Launch Office 365 applications with seamless Linux-to-Windows path translation."""

from __future__ import annotations

import ctypes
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

_X11_IS_VIEWABLE = 2
_XA_CARDINAL = 6


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p),
        ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int),
        ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


_X11_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


@_X11_ERROR_HANDLER
def _ignore_x11_error(_display: ctypes.c_void_p, _error: ctypes.c_void_p) -> int:
    return 0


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


def _normalize_powerpoint_title(title: str) -> str:
    """Strip trailing Office license/status suffix like ' (Unlicensed Product)' after 'PowerPoint'."""
    if title.endswith(")"):
        idx = title.rfind(" (")
        if idx != -1:
            candidate = title[:idx]
            if candidate == "PowerPoint" or candidate.endswith(" - PowerPoint"):
                return candidate
    return title


def _is_powerpoint_window_title(title: str) -> bool:
    """Return True if a window title is PowerPoint's main window (not splash or modal dialog)."""
    if not title:
        return False
    normalized = _normalize_powerpoint_title(title.strip())
    return normalized == "PowerPoint" or (
        normalized.endswith(" - PowerPoint") and normalized != "Opening - PowerPoint"
    )


def _is_powerpoint_main_window_title(wmctrl_line: str, with_pid: bool = False) -> bool:
    """Return True if a `wmctrl` line is PowerPoint's main window (not splash or modal dialog)."""
    _pid, title = _parse_wmctrl_line(wmctrl_line, with_pid=with_pid)
    return _is_powerpoint_window_title(title)


def _has_powerpoint_x11_window(
    env: Dict[str, str],
    pids: Optional[set[int]] = None,
    visible_only: bool = False,
) -> Optional[bool]:
    """Check X11 top-level windows (including unmapped /EMBEDDING windows) via libX11.

    Returns True if a matching PowerPoint main window exists, False if none exists,
    or None if X11 cannot be queried.
    """
    display_name = env.get("DISPLAY") or os.environ.get("DISPLAY")
    if not display_name:
        return None
    try:
        x11 = ctypes.CDLL("libX11.so.6")
    except OSError:
        return None

    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x11.XInternAtom.restype = ctypes.c_ulong
    x11.XQueryTree.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
        ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XQueryTree.restype = ctypes.c_int
    x11.XGetWindowAttributes.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(_XWindowAttributes),
    ]
    x11.XGetWindowAttributes.restype = ctypes.c_int
    x11.XGetWindowProperty.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_long,
        ctypes.c_long,
        ctypes.c_int,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    x11.XGetWindowProperty.restype = ctypes.c_int
    x11.XFetchName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_char_p)]
    x11.XFetchName.restype = ctypes.c_int
    x11.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    x11.XSetErrorHandler.restype = ctypes.c_void_p
    x11.XFree.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

    dpy = x11.XOpenDisplay(display_name.encode("utf-8", errors="ignore"))
    if not dpy:
        return None

    prev_handler = x11.XSetErrorHandler(_ignore_x11_error)
    try:
        root = x11.XDefaultRootWindow(dpy)
        atom_pid = x11.XInternAtom(dpy, b"_NET_WM_PID", 1)
        atom_net_name = x11.XInternAtom(dpy, b"_NET_WM_NAME", 1)
        atom_utf8 = x11.XInternAtom(dpy, b"UTF8_STRING", 1)

        stack: List[int] = [int(root)]
        visited: set[int] = {int(root)}
        while stack:
            parent = stack.pop()
            root_ret = ctypes.c_ulong()
            parent_ret = ctypes.c_ulong()
            children = ctypes.POINTER(ctypes.c_ulong)()
            nchildren = ctypes.c_uint()
            if not x11.XQueryTree(
                dpy,
                parent,
                ctypes.byref(root_ret),
                ctypes.byref(parent_ret),
                ctypes.byref(children),
                ctypes.byref(nchildren),
            ):
                if parent == int(root):
                    return None
                continue
            try:
                child_ids = [int(children[i]) for i in range(nchildren.value)]
            finally:
                if children:
                    x11.XFree(children)

            for win in child_ids:
                if win in visited:
                    continue
                visited.add(win)
                if visible_only:
                    attrs = _XWindowAttributes()
                    if not x11.XGetWindowAttributes(dpy, win, ctypes.byref(attrs)):
                        continue
                    if attrs.map_state != _X11_IS_VIEWABLE:
                        continue

                # Descend into child windows (including reparenting WM frames) before PID filtering.
                stack.append(win)

                if pids is not None:
                    win_pid: Optional[int] = None
                    if atom_pid:
                        actual_type = ctypes.c_ulong()
                        actual_fmt = ctypes.c_int()
                        nitems = ctypes.c_ulong()
                        bytes_after = ctypes.c_ulong()
                        prop = ctypes.c_void_p()
                        if (
                            x11.XGetWindowProperty(
                                dpy,
                                win,
                                atom_pid,
                                0,
                                1,
                                0,
                                _XA_CARDINAL,
                                ctypes.byref(actual_type),
                                ctypes.byref(actual_fmt),
                                ctypes.byref(nitems),
                                ctypes.byref(bytes_after),
                                ctypes.byref(prop),
                            )
                            == 0
                            and prop.value
                            and nitems.value == 1
                        ):
                            win_pid = int(ctypes.cast(prop, ctypes.POINTER(ctypes.c_uint32)).contents.value)
                        if prop.value:
                            x11.XFree(prop)
                    if win_pid is None or win_pid not in pids:
                        continue

                title = ""
                if atom_net_name and atom_utf8:
                    actual_type = ctypes.c_ulong()
                    actual_fmt = ctypes.c_int()
                    nitems = ctypes.c_ulong()
                    bytes_after = ctypes.c_ulong()
                    prop = ctypes.c_void_p()
                    if (
                        x11.XGetWindowProperty(
                            dpy,
                            win,
                            atom_net_name,
                            0,
                            1024,
                            0,
                            atom_utf8,
                            ctypes.byref(actual_type),
                            ctypes.byref(actual_fmt),
                            ctypes.byref(nitems),
                            ctypes.byref(bytes_after),
                            ctypes.byref(prop),
                        )
                        == 0
                        and prop.value
                        and nitems.value > 0
                    ):
                        raw = ctypes.string_at(prop.value, nitems.value)
                        title = raw.decode("utf-8", errors="replace")
                    if prop.value:
                        x11.XFree(prop)

                if not title:
                    name_ptr = ctypes.c_char_p()
                    if x11.XFetchName(dpy, win, ctypes.byref(name_ptr)) and name_ptr.value:
                        title = name_ptr.value.decode("utf-8", errors="replace")
                        x11.XFree(name_ptr)

                if _is_powerpoint_window_title(title):
                    return True
        return False
    finally:
        x11.XSetErrorHandler(prev_handler)
        x11.XCloseDisplay(dpy)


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


def _uses_native_wayland(pids: set[int]) -> bool:
    """Return True if any POWERPNT.EXE process is using winewayland.drv without winex11.drv."""
    for pid in pids:
        try:
            maps = Path(f"/proc/{pid}/maps").read_text(encoding="utf-8", errors="ignore").lower()
        except OSError:
            continue
        if "winewayland.drv" in maps and "winex11.drv" not in maps:
            return True
    return False


def _has_powerpoint_window(env: Dict[str, str], pids: Optional[set[int]] = None) -> Optional[bool]:
    """Return True if a visible PowerPoint main window is open (matching `pids` when given), False if none, or None if X11/wmctrl are unavailable."""
    if not (env.get("DISPLAY") or os.environ.get("DISPLAY")):
        return None
    if pids and _uses_native_wayland(pids):
        return None
    wmctrl = shutil.which("wmctrl")
    if wmctrl:
        try:
            res = subprocess.run(
                [wmctrl, "-lp"],
                env=env,
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                for line in (res.stdout or "").splitlines():
                    if not _is_powerpoint_main_window_title(line, with_pid=True):
                        continue
                    pid, _title = _parse_wmctrl_line(line, with_pid=True)
                    if pids is not None and pid is not None and pid > 0 and pid not in pids:
                        continue
                    return True
                return False
        except (OSError, subprocess.SubprocessError):
            pass
    return _has_powerpoint_x11_window(env, pids=pids, visible_only=True)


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
    prefix_path: Optional[Path] = None,
    timeout: float = 30.0,
) -> bool:
    """Wait until PowerPoint's main window (including hidden /EMBEDDING window) is ready for IPC."""
    has_display = bool(env.get("DISPLAY") or os.environ.get("DISPLAY"))
    use_x11 = has_display
    wmctrl = shutil.which("wmctrl")
    use_wmctrl = bool(wmctrl and has_display)
    deadline = time.monotonic() + (timeout if (use_x11 or use_wmctrl) else min(timeout, 5.0))

    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        if use_x11:
            pids = _powerpoint_pids(prefix_path) if prefix_path is not None else None
            if prefix_path is not None and not pids:
                time.sleep(0.2)
                continue
            if pids and _uses_native_wayland(pids):
                use_x11 = False
                use_wmctrl = False
                deadline = min(deadline, time.monotonic() + 5.0)
                time.sleep(0.2)
                continue
            found = _has_powerpoint_x11_window(env, pids=pids, visible_only=False)
            if found is True:
                time.sleep(0.5)
                return proc.poll() is None
            if found is None:
                use_x11 = False
                if not use_wmctrl:
                    deadline = min(deadline, time.monotonic() + 5.0)
        if not use_x11 and use_wmctrl:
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
                    deadline = min(deadline, time.monotonic() + 5.0)
                    continue
                for line in (res.stdout or "").splitlines():
                    if _is_powerpoint_main_window_title(line):
                        time.sleep(0.5)
                        return proc.poll() is None
            except (OSError, subprocess.SubprocessError):
                use_wmctrl = False
                deadline = min(deadline, time.monotonic() + 5.0)
                continue
        time.sleep(0.2)
    # When X11/wmctrl probing is active, timing out without seeing the main window means
    # PowerPoint is not confirmed ready yet — do not send IPC that could crash it.
    if use_x11 or use_wmctrl:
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
    # Wait out any windowless POWERPNT.EXE teardown from a just-closed instance, then start
    # PowerPoint invisibly with /EMBEDDING (no Start screen or second window) and hand off the
    # file via its native single-instance IPC once its hidden main window is ready.
    if key == "powerpoint":
        ppt_running = _wait_for_powerpoint_teardown(cfg.prefix_path, env)
        if (
            translated_files
            and not any(a.lower() == "/safe" for a in extra_args)
            and not ppt_running
        ):
            main_cmd: List[str] = [str(runner.wine_bin), str(installed[key]), "/EMBEDDING"]
            main_proc = subprocess.Popen(main_cmd, env=env)
            if _wait_for_powerpoint_main_window(main_proc, env, prefix_path=cfg.prefix_path):
                ipc_cmd: List[str] = [
                    str(runner.wine_bin),
                    str(installed[key]),
                    *default_args,
                    *extra_args,
                    *translated_files,
                ]
                subprocess.run(ipc_cmd, env=env, check=False)
                return main_proc.wait()
            if main_proc.poll() is None:
                main_proc.terminate()
                try:
                    return main_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    main_proc.kill()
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
