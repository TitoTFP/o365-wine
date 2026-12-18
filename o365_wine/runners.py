"""Wine runner discovery, selection, environment setup, and managed runner downloads."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import Config

RUNNER_SOURCES: Dict[str, Dict[str, str]] = {
    "wine-o365": {
        "repo": "TitoTFP/o365-wine",
        "pattern": r"wine-.*-o365-wow64\.tar\.xz$",
        "description": "o365-wine patched Wine 12 WoW64 (recommended — includes all Office 365 fixes)",
    },
    "wine-wow64": {
        "repo": "Kron4ek/Wine-Builds",
        "pattern": r"wine-.*-amd64-wow64\.tar\.xz$",
        "description": "Kron4ek Wine WoW64 (upstream stock Wine WoW64)",
    },
    "wine-staging": {
        "repo": "Kron4ek/Wine-Builds",
        "pattern": r"wine-.*-staging-amd64\.tar\.xz$",
        "description": "Kron4ek Wine Staging amd64",
    },
    "ge-proton": {
        "repo": "GloriousEggroll/proton-ge-custom",
        "pattern": r"^GE-Proton\d+-\d+(?:-x86_64)?\.tar\.gz$",
        "description": "GE-Proton (Valve/GloriousEggroll Wine build, x86_64)",
    },
}


@dataclass(frozen=True)
class WineRunner:
    name: str
    kind: str  # managed, bottles, proton, system, custom
    bin_dir: Path
    wine_bin: Path
    wineserver_bin: Optional[Path] = None
    wineboot_bin: Optional[Path] = None
    winepath_bin: Optional[Path] = None
    version_raw: str = ""
    version_tuple: Tuple[int, int] = (0, 0)

    @property
    def is_modern(self) -> bool:
        """Wine 9.0+ (or Proton/Soda based on Wine 9+) is strongly recommended for Office 365."""
        return self.version_tuple >= (9, 0) or self.kind in ("proton", "bottles")

    @property
    def is_wow64(self) -> bool:
        """True for Wine WoW64 builds that reject WINEARCH=win32 and run 32-bit apps in win64 prefixes."""
        return "wow64" in self.name.lower() or "wow64" in str(self.wine_bin).lower()

    @property
    def is_o365_patched(self) -> bool:
        """True for o365-wine's source-patched Wine runner."""
        return "o365" in self.name.lower()


def parse_wine_version(output: str) -> Tuple[int, int]:
    """Parse `wine --version` output into (major, minor)."""
    match = re.search(r"wine-(\d+)\.(\d+)", output)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = re.search(r"(\d+)\.(\d+)", output)
    if match:
        return int(match.group(1)), int(match.group(2))
    return (0, 0)


def probe_wine_version(wine_bin: Path) -> Tuple[str, Tuple[int, int]]:
    try:
        proc = subprocess.run(
            [str(wine_bin), "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        raw = (proc.stdout or proc.stderr or "").strip().splitlines()
        line = raw[0] if raw else ""
        return line, parse_wine_version(line)
    except (OSError, subprocess.SubprocessError):
        return "", (0, 0)


def _runner_from_bin_dir(
    name: str, kind: str, bin_dir: Path, probe: bool = True
) -> Optional[WineRunner]:
    wine_bin = bin_dir / "wine"
    if not wine_bin.is_file():
        wine_bin = bin_dir / "wine64"
    if not wine_bin.is_file():
        return None

    wineserver = bin_dir / "wineserver"
    wineboot = bin_dir / "wineboot"
    winepath = bin_dir / "winepath"

    version_raw, version_tuple = probe_wine_version(wine_bin) if probe else ("", (0, 0))
    return WineRunner(
        name=name,
        kind=kind,
        bin_dir=bin_dir,
        wine_bin=wine_bin,
        wineserver_bin=wineserver if wineserver.is_file() else None,
        wineboot_bin=wineboot if wineboot.is_file() else None,
        winepath_bin=winepath if winepath.is_file() else None,
        version_raw=version_raw,
        version_tuple=version_tuple,
    )


def _discover_dir_runners(base_dir: Path, kind: str, probe: bool = True) -> List[WineRunner]:
    found: List[WineRunner] = []
    if not base_dir.is_dir():
        return found
    for entry in sorted(base_dir.iterdir(), reverse=True):
        if not entry.is_dir():
            continue
        for rel in (Path("bin"), Path("files/bin")):
            candidate = entry / rel
            runner = _runner_from_bin_dir(entry.name, kind, candidate, probe=probe)
            if runner is not None:
                found.append(runner)
                break
    return found


def detect_runners(
    runners_dir: Optional[Path] = None,
    home: Optional[Path] = None,
    probe: bool = True,
) -> List[WineRunner]:
    """Discover all available Wine/Proton/Soda runners on the system."""
    home_dir = home or Path.home()
    managed_dir = runners_dir or (home_dir / ".local" / "share" / "o365-wine" / "runners")

    runners: List[WineRunner] = []
    runners.extend(_discover_dir_runners(managed_dir, "managed", probe=probe))
    runners.extend(
        _discover_dir_runners(
            home_dir / ".local" / "share" / "bottles" / "runners", "bottles", probe=probe
        )
    )
    for steam_dir in (
        home_dir / ".steam" / "root" / "compatibilitytools.d",
        home_dir / ".local" / "share" / "Steam" / "compatibilitytools.d",
    ):
        runners.extend(_discover_dir_runners(steam_dir, "proton", probe=probe))

    # System Wine installations
    seen_bins: set[Path] = {r.wine_bin.resolve() for r in runners}
    system_candidates: List[Tuple[str, Path]] = [
        ("wine-staging", Path("/opt/wine-staging/bin")),
        ("wine-devel", Path("/opt/wine-devel/bin")),
        ("wine-stable", Path("/opt/wine-stable/bin")),
    ]
    which_wine = shutil.which("wine") or shutil.which("wine64")
    if which_wine:
        system_candidates.append(("system-wine", Path(which_wine).parent))

    for name, bin_dir in system_candidates:
        runner = _runner_from_bin_dir(name, "system", bin_dir, probe=probe)
        if runner is not None and runner.wine_bin.resolve() not in seen_bins:
            seen_bins.add(runner.wine_bin.resolve())
            runners.append(runner)

    return runners


def select_runner(
    cfg: Config,
    override: Optional[str] = None,
    runners: Optional[List[WineRunner]] = None,
) -> Optional[WineRunner]:
    """Select the best Wine runner based on explicit override, config, or version priority."""
    requested = override or cfg.runner
    if requested:
        req_path = Path(requested).expanduser()
        if req_path.is_file():
            return _runner_from_bin_dir(req_path.name, "custom", req_path.parent)
        if req_path.is_dir():
            for rel in (Path("."), Path("bin"), Path("files/bin")):
                candidate = _runner_from_bin_dir(req_path.name, "custom", req_path / rel)
                if candidate is not None:
                    return candidate

    available = runners if runners is not None else detect_runners(cfg.runners_dir)
    if requested:
        for r in available:
            if r.name == requested or requested.lower() in r.name.lower():
                return r
        return None

    if not available:
        return None

    # Prefer o365-patched modern runners, then other modern runners (Wine >= 9.0) over old system Wine
    kind_rank = {"managed": 3, "bottles": 2, "proton": 2, "system": 1, "custom": 4}
    available_sorted = sorted(
        available,
        key=lambda r: (
            1 if r.is_o365_patched else 0,
            1 if r.is_modern else 0,
            r.version_tuple,
            kind_rank.get(r.kind, 0),
        ),
        reverse=True,
    )
    return available_sorted[0]


def build_wine_env(
    cfg: Config,
    runner: WineRunner,
    extra: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Construct the environment variables for executing a command inside the Office prefix."""
    env = os.environ.copy()
    env["WINEPREFIX"] = str(cfg.prefix_path)
    # WoW64 Wine builds run 32-bit apps inside a win64 prefix and reject WINEARCH=win32
    env["WINEARCH"] = "win64" if (cfg.arch == "win32" and runner.is_wow64) else cfg.arch
    env["WINEDEBUG"] = env.get("WINEDEBUG", "-all")
    env["WINE"] = str(runner.wine_bin)
    if runner.wineserver_bin:
        env["WINESERVER"] = str(runner.wineserver_bin)

    existing_path = env.get("PATH", "")
    env["PATH"] = f"{runner.bin_dir}:{existing_path}" if existing_path else str(runner.bin_dir)

    # Enable esync/fsync for responsiveness unless explicitly disabled by user
    env.setdefault("WINEESYNC", "1")
    env.setdefault("WINEFSYNC", "1")

    # Ensure critical Office DLL overrides are active even before/after registry import
    default_overrides = "riched20=n,b;msxml6=n,b;gdiplus=n,b"
    if existing_overrides := env.get("WINEDLLOVERRIDES"):
        env["WINEDLLOVERRIDES"] = f"{default_overrides};{existing_overrides}"
    else:
        env["WINEDLLOVERRIDES"] = default_overrides

    if extra:
        env.update(extra)
    return env


def wait_for_wineserver(
    runner: WineRunner,
    env: Dict[str, str],
    timeout: int = 15,
    kill_on_timeout: bool = False,
) -> None:
    """Wait for wineserver to exit without hanging indefinitely on background services.

    Office Click-to-Run registers a persistent background service (`OfficeClickToRun.exe /service`)
    that keeps `wineserver -w` blocked indefinitely. By default this simply stops waiting after
    `timeout` seconds so running Office apps (e.g. during `o365-wine repair`) are never killed;
    set `kill_on_timeout=True` only when tearing down the prefix after installation.
    """
    if not runner.wineserver_bin:
        return
    try:
        subprocess.run(
            [str(runner.wineserver_bin), "-w"],
            env=env,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        if not kill_on_timeout:
            return
        try:
            subprocess.run(
                [str(runner.wineserver_bin), "-k"],
                env=env,
                check=False,
                timeout=10,
            )
            subprocess.run(
                [str(runner.wineserver_bin), "-w"],
                env=env,
                check=False,
                timeout=10,
            )
        except subprocess.TimeoutExpired:
            pass


def _safe_extract_tar(tar: tarfile.TarFile, dest: Path) -> None:
    dest_resolved = dest.resolve()
    for member in tar.getmembers():
        member_path = (dest / member.name).resolve()
        if not str(member_path).startswith(str(dest_resolved) + os.sep) and member_path != dest_resolved:
            raise ValueError(f"Unsafe path in archive: {member.name}")
    tar.extractall(dest)


def _fetch_assets_from_html(repo: str) -> List[Tuple[str, str]]:
    """Fallback when api.github.com is rate-limited: resolve latest tag and expanded_assets HTML."""
    latest_url = f"https://github.com/{repo}/releases/latest"
    req = urllib.request.Request(latest_url, headers={"User-Agent": "o365-wine/0.1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        final_url = resp.geturl()

    tag = final_url.rstrip("/").split("/")[-1]
    assets_url = f"https://github.com/{repo}/releases/expanded_assets/{tag}"
    req2 = urllib.request.Request(assets_url, headers={"User-Agent": "o365-wine/0.1.0"})
    with urllib.request.urlopen(req2, timeout=30) as resp2:
        html = resp2.read().decode("utf-8", errors="ignore")

    matches = re.findall(
        rf'href="(/{re.escape(repo)}/releases/download/[^"]+)"',
        html,
    )
    results: List[Tuple[str, str]] = []
    for rel_href in matches:
        name = rel_href.rsplit("/", 1)[-1]
        results.append((name, f"https://github.com{rel_href}"))
    return results


def fetch_latest_runner_asset(source_key: str) -> Tuple[str, str]:
    """Query GitHub Releases for the latest tarball URL matching `source_key`."""
    if source_key not in RUNNER_SOURCES:
        raise ValueError(
            f"Unknown runner source '{source_key}'. Choose from: {', '.join(RUNNER_SOURCES)}"
        )
    spec = RUNNER_SOURCES[source_key]
    pattern = re.compile(spec["pattern"])

    assets: List[Tuple[str, str]] = []
    api_url = f"https://api.github.com/repos/{spec['repo']}/releases/latest"
    headers = {"User-Agent": "o365-wine/0.1.0", "Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        req = urllib.request.Request(api_url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            release = json.loads(resp.read().decode("utf-8"))
        for asset in release.get("assets", []):
            assets.append((asset.get("name", ""), asset.get("browser_download_url", "")))
    except Exception:
        assets = _fetch_assets_from_html(spec["repo"])

    for name, url in assets:
        if pattern.search(name):
            return name, url

    raise RuntimeError(f"No matching release asset found for {source_key} in {spec['repo']}")


def install_managed_runner(
    source_key: str,
    runners_dir: Path,
    cache_dir: Path,
) -> WineRunner:
    """Download and extract a managed modern Wine/GE-Proton runner."""
    asset_name, download_url = fetch_latest_runner_asset(source_key)
    cache_dir.mkdir(parents=True, exist_ok=True)
    runners_dir.mkdir(parents=True, exist_ok=True)

    archive_path = cache_dir / asset_name
    etag_path = cache_dir / f"{asset_name}.etag"
    headers = {"User-Agent": "o365-wine/0.1.0"}
    if archive_path.is_file() and etag_path.is_file():
        cached_etag = etag_path.read_text(encoding="utf-8", errors="ignore").strip()
        if cached_etag:
            headers["If-None-Match"] = cached_etag

    part_path = cache_dir / f"{asset_name}.part"
    req = urllib.request.Request(download_url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            print(f"Downloading {asset_name} from {download_url} ...")
            with open(part_path, "wb") as out:
                shutil.copyfileobj(resp, out)
            os.replace(part_path, archive_path)
            etag = resp.headers.get("ETag")
            if etag:
                etag_path.write_text(etag.strip(), encoding="utf-8")
            else:
                etag_path.unlink(missing_ok=True)
    except urllib.error.HTTPError as exc:
        part_path.unlink(missing_ok=True)
        if exc.code == 304 and archive_path.is_file():
            print(f"Using up-to-date cached {asset_name} ...")
        else:
            raise
    except BaseException:
        part_path.unlink(missing_ok=True)
        raise

    print(f"Extracting {asset_name} into {runners_dir} ...")
    top_level_dirs: List[str] = []
    with tarfile.open(archive_path, "r:*") as tar:
        seen_top: set[str] = set()
        for member in tar.getmembers():
            parts = Path(member.name).parts
            if parts and parts[0] not in (".", "..") and parts[0] not in seen_top:
                seen_top.add(parts[0])
                top_level_dirs.append(parts[0])
        _safe_extract_tar(tar, runners_dir)

    candidates = [runners_dir / name for name in top_level_dirs]
    for entry in candidates:
        if not entry.is_dir():
            continue
        for rel in (Path("bin"), Path("files/bin")):
            runner = _runner_from_bin_dir(entry.name, "managed", entry / rel)
            if runner is not None:
                return runner

    raise RuntimeError(f"Extracted {asset_name}, but could not locate a wine binary inside {runners_dir}")
