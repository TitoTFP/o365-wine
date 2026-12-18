"""Command-line interface for o365-wine."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__
from .config import Config, OFFICE_APPS, PRODUCT_PRESETS, load_config, save_config
from .desktop import install_desktop_entries, uninstall_desktop_entries
from .dlls import find_installed_apps
from .doctor import run_doctor
from .installer import install_office_odt
from .launcher import launch_app, launch_exe, launch_tool
from .prefix import (
    detect_prefix_arch,
    init_prefix,
    read_prefix_state,
    repair_prefix,
    run_winetricks,
    write_prefix_state,
)
from .registry import apply_registry_patches, inspect_registry_patches
from .runners import RUNNER_SOURCES, detect_runners, install_managed_runner, select_runner


def _require_runner(cfg: Config, override: Optional[str] = None):
    runner = select_runner(cfg, override=override)
    if runner is None:
        print(
            "Error: No Wine runner found.\n"
            "Install a modern managed runner automatically with:\n"
            "  o365-wine runner install wine-wow64\n"
            "or install WineHQ (>= 9.0) via your Linux distribution.",
            file=sys.stderr,
        )
        sys.exit(1)
    if not runner.is_modern:
        print(
            f"Warning: Selected runner '{runner.name}' ({runner.version_raw}) is older than Wine 9.0.\n"
            "Office 365 may fail to install or sign in. Recommended: `o365-wine runner install wine-wow64`.",
            file=sys.stderr,
        )
    return runner


def cmd_doctor(cfg: Config, _args: argparse.Namespace) -> int:
    results = run_doctor(cfg)
    has_fail = False
    for r in results:
        tag = f"[{r.status}]"
        print(f"{tag:6s} {r.name}: {r.detail}")
        if r.fix:
            print(f"       -> {r.fix}")
        if r.status == "FAIL":
            has_fail = True
    return 1 if has_fail else 0


def cmd_status(cfg: Config, _args: argparse.Namespace) -> int:
    runner = select_runner(cfg)
    installed = find_installed_apps(cfg.prefix_path)
    patches = inspect_registry_patches(cfg.prefix_path)
    state = read_prefix_state(cfg.prefix_path)

    print(f"o365-wine {__version__}")
    print(f"  Prefix:     {cfg.prefix_path} ({'exists' if cfg.prefix_path.is_dir() else 'not created'})")
    print(f"  Arch:       {cfg.arch}")
    print(f"  Product:    {cfg.product_id} ({PRODUCT_PRESETS.get(cfg.product_id, 'custom')})")
    print(f"  Language:   {cfg.language} | Channel: {cfg.channel}")
    if runner:
        print(f"  Runner:     {runner.name} ({runner.version_raw or runner.kind}) -> {runner.wine_bin}")
    else:
        print("  Runner:     (none detected)")
    if state:
        print(f"  Last init:  {state.get('updated_at', 'unknown')}")
    print(f"  Apps:       {', '.join(sorted(installed)) if installed else '(none installed)'}")
    patch_summary = ", ".join(f"{k}={'on' if v else 'off'}" for k, v in patches.items())
    print(f"  Patches:    {patch_summary}")
    return 0


def cmd_runner(cfg: Config, args: argparse.Namespace) -> int:
    sub = args.runner_cmd
    if sub == "list":
        runners = detect_runners(cfg.runners_dir)
        selected = select_runner(cfg, runners=runners)
        if not runners:
            print("No Wine runners detected.")
            print("Available managed runners to install:")
            for key, spec in RUNNER_SOURCES.items():
                print(f"  - {key}: {spec['description']}")
            return 0
        for r in runners:
            marker = "*" if selected and r.wine_bin == selected.wine_bin else " "
            print(f"{marker} {r.name} [{r.kind}] ({r.version_raw or 'unknown'}) -> {r.wine_bin}")
        return 0

    if sub == "install":
        source = args.source
        runner = install_managed_runner(source, cfg.runners_dir, cfg.cache_dir)
        cfg.runner = runner.name
        save_config(cfg)
        print(f"Installed and selected runner: {runner.name} ({runner.version_raw}) at {runner.wine_bin}")
        return 0

    if sub == "use":
        runner = select_runner(cfg, override=args.name)
        if runner is None:
            print(f"Error: Runner '{args.name}' not found.", file=sys.stderr)
            return 1
        cfg.runner = args.name
        save_config(cfg)
        print(f"Active runner set to: {runner.name} ({runner.wine_bin})")
        return 0

    return 1


def _validate_prefix_arch(cfg: Config, runner) -> Optional[str]:
    existing_arch = detect_prefix_arch(cfg.prefix_path)
    effective_arch = "win64" if (cfg.arch == "win32" and runner.is_wow64) else cfg.arch
    if existing_arch and existing_arch != effective_arch:
        return (
            f"Prefix {cfg.prefix_path} already exists with arch '{existing_arch}', "
            f"which conflicts with requested '{effective_arch}'. "
            "Use a separate --prefix or remove the existing prefix first."
        )
    return None


def cmd_init(cfg: Config, args: argparse.Namespace) -> int:
    if args.arch:
        cfg.arch = args.arch
    if args.webview2:
        cfg.enable_webview2 = True
    runner = _require_runner(cfg, override=args.runner)
    if err := _validate_prefix_arch(cfg, runner):
        print(f"Error: {err}", file=sys.stderr)
        return 1
    init_prefix(cfg, runner, skip_winetricks=args.skip_winetricks)
    save_config(cfg)
    print(f"Prefix ready at {cfg.prefix_path}")
    return 0


def cmd_install(cfg: Config, args: argparse.Namespace) -> int:
    if args.product:
        cfg.product_id = args.product
    if args.lang:
        cfg.language = args.lang
    if args.channel:
        cfg.channel = args.channel
    if args.version:
        cfg.office_version = args.version
    if args.arch:
        cfg.arch = args.arch
    if args.sca:
        cfg.shared_computer_licensing = True
    if args.webview2:
        cfg.enable_webview2 = True

    installer_path = Path(args.installer) if args.installer else None
    if (
        args.download_only
        and installer_path is not None
        and "officedeploymenttool" not in installer_path.name.lower()
        and installer_path.name.lower() != "setup.exe"
    ):
        print(
            "Error: --download-only is only supported with the Office Deployment Tool (ODT), "
            "not a standalone installer executable.",
            file=sys.stderr,
        )
        return 1

    runner = _require_runner(cfg, override=args.runner)
    if err := _validate_prefix_arch(cfg, runner):
        print(f"Error: {err}", file=sys.stderr)
        return 1

    state = read_prefix_state(cfg.prefix_path)
    needs_init = state is None or (
        not args.skip_winetricks and not state.get("winetricks_applied", False)
    )
    if needs_init:
        init_prefix(cfg, runner, skip_winetricks=args.skip_winetricks)
    elif cfg.enable_webview2 and not args.skip_winetricks and not state.get("webview2_installed", False):
        run_winetricks(cfg, runner, ["webview2"])
        apply_registry_patches(cfg, runner)
        write_prefix_state(cfg, runner, webview2_installed=True)

    save_config(cfg)

    try:
        dll_result = install_office_odt(
            cfg,
            runner,
            installer_override=installer_path,
            download_only=args.download_only,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.download_only:
        print(f"Office 365 files downloaded to {cfg.odt_dir}")
        return 0

    if dll_result.copied:
        print(f"Synced Click-to-Run DLLs: {', '.join(dll_result.copied)}")

    if not args.skip_desktop:
        cli_bin = shutil.which("o365-wine") or "o365-wine"
        install_desktop_entries(cli_bin=cli_bin, set_defaults=args.set_defaults)
        print("Installed Linux desktop shortcuts (.desktop) and CLI shims (o365-word, o365-excel, ...).")

    installed = find_installed_apps(cfg.prefix_path)
    if installed:
        print(f"Installation complete! Installed apps: {', '.join(sorted(installed))}")
        print("Launch Word with: o365-wine word  (or `o365-word`)")
    else:
        print(
            "Installer finished, but Office executables were not detected yet. "
            "Run `o365-wine doctor` to inspect the prefix."
        )
    return 0


def cmd_run(cfg: Config, args: argparse.Namespace) -> int:
    runner = _require_runner(cfg, override=getattr(args, "runner", None))
    try:
        return launch_app(cfg, runner, args.app, files=args.files)
    except (ValueError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def cmd_exec(cfg: Config, args: argparse.Namespace) -> int:
    runner = _require_runner(cfg, override=args.runner)
    return launch_exe(cfg, runner, args.exe, args=args.exe_args)


def cmd_repair(cfg: Config, args: argparse.Namespace) -> int:
    runner = _require_runner(cfg, override=args.runner)
    result = repair_prefix(cfg, runner)
    print(
        f"Repair complete. Copied DLLs: {len(result.copied)}, "
        f"Unchanged: {len(result.unchanged)}, Missing: {len(result.missing)}"
    )
    return 0


def cmd_winetricks(cfg: Config, args: argparse.Namespace) -> int:
    runner = _require_runner(cfg, override=args.runner)
    run_winetricks(cfg, runner, args.verbs)
    return 0


def cmd_tool(cfg: Config, tool: str, runner_override: Optional[str] = None) -> int:
    runner = _require_runner(cfg, override=runner_override)
    return launch_tool(cfg, runner, tool)


def cmd_desktop(_cfg: Config, args: argparse.Namespace) -> int:
    if args.desktop_cmd == "install":
        cli_bin = shutil.which("o365-wine") or "o365-wine"
        res = install_desktop_entries(cli_bin=cli_bin, set_defaults=args.set_defaults)
        print(
            f"Installed {len(res['desktop'])} desktop entries, "
            f"{len(res['icons'])} icons, and {len(res['shims'])} CLI shims."
        )
        return 0
    if args.desktop_cmd == "uninstall":
        removed = uninstall_desktop_entries()
        print(f"Removed {len(removed)} desktop integration files.")
        return 0
    return 1


def cmd_config(cfg: Config, args: argparse.Namespace) -> int:
    if args.config_cmd == "show":
        print(json.dumps(asdict(cfg), indent=2))
        return 0
    if args.config_cmd == "set":
        key, raw_val = args.key, args.value
        if not hasattr(cfg, key):
            print(f"Error: Unknown config key '{key}'.", file=sys.stderr)
            return 1
        current = getattr(cfg, key)
        if isinstance(current, bool):
            val: object = raw_val.lower() in ("1", "true", "yes", "on")
        elif isinstance(current, list):
            val = raw_val.split(",") if raw_val else []
        elif isinstance(current, int):
            val = int(raw_val)
        else:
            val = None if raw_val.lower() in ("none", "null", "") else raw_val
        setattr(cfg, key, val)
        path = save_config(cfg)
        print(f"Updated {key}={val!r} in {path}")
        return 0
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="o365-wine",
        description="Wine-based compatibility layer for Microsoft Office 365 on Linux.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--prefix", help="Override Wine prefix path")
    parser.add_argument("--runner", help="Override Wine runner name or binary path")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Check Wine, libraries, winetricks, and Office prefix health")
    sub.add_parser("status", help="Show active runner, prefix, installed apps, and patches")

    # runner
    p_runner = sub.add_parser("runner", help="Manage Wine/GE-Proton runners")
    r_sub = p_runner.add_subparsers(dest="runner_cmd", required=True)
    r_sub.add_parser("list", help="List detected Wine runners")
    p_rinst = r_sub.add_parser("install", help="Download a managed modern Wine runner")
    p_rinst.add_argument(
        "source",
        nargs="?",
        default="wine-wow64",
        choices=list(RUNNER_SOURCES.keys()),
        help="Runner build to download (default: wine-wow64)",
    )
    p_ruse = r_sub.add_parser("use", help="Select a detected runner or custom path")
    p_ruse.add_argument("name", help="Runner name or path to wine binary/directory")

    # init
    p_init = sub.add_parser("init", help="Initialize Wine prefix and apply Office 365 patches")
    p_init.add_argument("--arch", choices=("win64", "win32"), help="Prefix architecture")
    p_init.add_argument("--webview2", action="store_true", help="Install WebView2 for OAuth sign-in")
    p_init.add_argument("--skip-winetricks", action="store_true", help="Skip winetricks verbs")

    # install
    p_inst = sub.add_parser("install", help="Download and install Microsoft Office 365")
    p_inst.add_argument(
        "--product",
        choices=list(PRODUCT_PRESETS.keys()),
        help="Microsoft 365 / Office product ID",
    )
    p_inst.add_argument("--lang", help="Office language code (e.g. en-us, id-id)")
    p_inst.add_argument("--channel", help="Office update channel (default: Current)")
    p_inst.add_argument("--version", help="Pin a specific Office build version (e.g. 16.0.18129.20158)")
    p_inst.add_argument("--arch", choices=("win64", "win32"), help="Prefix & Office architecture")
    p_inst.add_argument("--sca", action="store_true", help="Enable Shared Computer Activation")
    p_inst.add_argument("--webview2", action="store_true", help="Install WebView2 runtime")
    p_inst.add_argument("--installer", help="Path to local ODT or OfficeSetup.exe")
    p_inst.add_argument("--download-only", action="store_true", help="Download Office files without installing")
    p_inst.add_argument("--skip-winetricks", action="store_true", help="Skip winetricks verbs")
    p_inst.add_argument("--skip-desktop", action="store_true", help="Skip .desktop shortcut creation")
    p_inst.add_argument("--set-defaults", action="store_true", help="Set as default handler for .docx/.xlsx/.pptx")

    # run
    p_run = sub.add_parser("run", help="Launch an Office 365 app with Linux path translation")
    p_run.add_argument("app", choices=list(OFFICE_APPS.keys()))
    p_run.add_argument("files", nargs="*", help="Linux file paths to open")

    # top-level app shortcuts
    for shortcut in ("word", "excel", "powerpoint", "onenote", "outlook"):
        p_sc = sub.add_parser(shortcut, help=f"Launch {OFFICE_APPS[shortcut].name}")
        p_sc.add_argument("files", nargs="*", help="Linux file paths to open")

    # exec
    p_exec = sub.add_parser("exec", help="Run a Windows .exe inside the Office prefix")
    p_exec.add_argument("exe", help="Windows executable path or command")
    p_exec.add_argument("exe_args", nargs=argparse.REMAINDER, help="Arguments to pass")

    # repair
    sub.add_parser("repair", help="Re-apply registry compatibility patches and Click-to-Run DLLs")

    # winetricks
    p_wt = sub.add_parser("winetricks", help="Run winetricks verbs inside the Office prefix")
    p_wt.add_argument("verbs", nargs="+", help="Winetricks verbs (e.g. webview2 corefonts)")

    # utilities
    sub.add_parser("winecfg", help="Open winecfg for the Office prefix")
    sub.add_parser("regedit", help="Open regedit for the Office prefix")
    sub.add_parser("shell", help="Open Windows cmd.exe inside the Office prefix")

    # desktop
    p_desk = sub.add_parser("desktop", help="Manage Linux desktop entries and MIME handlers")
    d_sub = p_desk.add_subparsers(dest="desktop_cmd", required=True)
    p_dinst = d_sub.add_parser("install", help="Install .desktop files, icons, and o365-* commands")
    p_dinst.add_argument("--set-defaults", action="store_true", help="Set as default for Office MIME types")
    d_sub.add_parser("uninstall", help="Remove .desktop files, icons, and o365-* commands")

    # config
    p_cfg = sub.add_parser("config", help="View or update persistent o365-wine configuration")
    c_sub = p_cfg.add_subparsers(dest="config_cmd", required=True)
    c_sub.add_parser("show", help="Print current configuration as JSON")
    p_cset = c_sub.add_parser("set", help="Set a configuration value")
    p_cset.add_argument("key", help="Configuration field name")
    p_cset.add_argument("value", help="New value")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config()

    if args.prefix:
        cfg.prefix = args.prefix
    if args.runner:
        cfg.runner = args.runner

    cmd = args.command
    if cmd == "doctor":
        return cmd_doctor(cfg, args)
    if cmd == "status":
        return cmd_status(cfg, args)
    if cmd == "runner":
        return cmd_runner(cfg, args)
    if cmd == "init":
        return cmd_init(cfg, args)
    if cmd == "install":
        return cmd_install(cfg, args)
    if cmd == "run":
        return cmd_run(cfg, args)
    if cmd in OFFICE_APPS:
        args.app = cmd
        return cmd_run(cfg, args)
    if cmd == "exec":
        return cmd_exec(cfg, args)
    if cmd == "repair":
        return cmd_repair(cfg, args)
    if cmd == "winetricks":
        return cmd_winetricks(cfg, args)
    if cmd == "winecfg":
        return cmd_tool(cfg, "winecfg", args.runner)
    if cmd == "regedit":
        return cmd_tool(cfg, "regedit", args.runner)
    if cmd == "shell":
        return cmd_tool(cfg, "cmd", args.runner)
    if cmd == "desktop":
        return cmd_desktop(cfg, args)
    if cmd == "config":
        return cmd_config(cfg, args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
