"""Tests for install.sh PATH persistence on Arch/CachyOS shells."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SH = REPO_ROOT / "install.sh"


class TestInstallScript(unittest.TestCase):
    def _run_install(
        self,
        home: Path,
        shell: str = "/bin/bash",
        include_local_bin: bool = False,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        base_path = "/usr/local/bin:/usr/bin:/bin"
        if include_local_bin:
            base_path = f"{home / '.local' / 'bin'}:{base_path}"
        env = {
            "HOME": str(home),
            "PATH": base_path,
            "SHELL": shell,
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "O365_WINE_NO_SYSTEM_LINK": "1",
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(INSTALL_SH)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )

    def test_persists_path_for_bash_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            res = self._run_install(home, shell="/bin/bash")
            bashrc = home / ".bashrc"
            self.assertTrue(bashrc.is_file())
            content = bashrc.read_text(encoding="utf-8")
            self.assertIn('export PATH="$HOME/.local/bin:$PATH"', content)
            self.assertIn("o365-wine runner install wine-o365", res.stdout)

            # Second run should not duplicate the PATH entry
            self._run_install(home, shell="/bin/bash")
            self.assertEqual(
                bashrc.read_text(encoding="utf-8").count('.local/bin'),
                1,
            )

    def test_appends_when_local_bin_only_in_comment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            bashrc = home / ".bashrc"
            bashrc.write_text(
                '# export PATH="$HOME/.local/bin:$PATH"\n',
                encoding="utf-8",
            )
            self._run_install(home, shell="/bin/bash")
            lines = [
                ln.strip()
                for ln in bashrc.read_text(encoding="utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            self.assertIn('export PATH="$HOME/.local/bin:$PATH"', lines)

    def test_persists_path_for_fish_on_cachyos(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            res = self._run_install(home, shell="/usr/bin/fish")
            fish_rc = home / ".config" / "fish" / "config.fish"
            self.assertTrue(fish_rc.is_file())
            self.assertIn(
                'fish_add_path -g "$HOME/.local/bin"',
                fish_rc.read_text(encoding="utf-8"),
            )
            self.assertIn("fish_add_path ~/.local/bin", res.stdout)

    def test_honors_xdg_config_home_and_zdotdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            custom_xdg = home / "custom-config"
            custom_zdotdir = home / "custom-zsh"
            self._run_install(
                home,
                shell="/usr/bin/fish",
                extra_env={"XDG_CONFIG_HOME": str(custom_xdg)},
            )
            self.assertTrue((custom_xdg / "fish" / "config.fish").is_file())
            self.assertFalse((home / ".config" / "fish" / "config.fish").exists())

            self._run_install(
                home,
                shell="/bin/zsh",
                extra_env={"ZDOTDIR": str(custom_zdotdir)},
            )
            self.assertTrue((custom_zdotdir / ".zshrc").is_file())
            self.assertFalse((home / ".zshrc").exists())

    def test_updates_profile_for_other_shells_even_with_secondary_rc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".bashrc").write_text("# existing\n", encoding="utf-8")
            self._run_install(home, shell="/bin/dash")
            self.assertTrue((home / ".profile").is_file())
            self.assertIn(
                'export PATH="$HOME/.local/bin:$PATH"',
                (home / ".profile").read_text(encoding="utf-8"),
            )

    def test_respects_no_path_update_opt_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self._run_install(
                home,
                shell="/bin/zsh",
                extra_env={"O365_WINE_NO_PATH_UPDATE": "1"},
            )
            self.assertFalse((home / ".zshrc").exists())

    def test_skips_rc_update_when_local_bin_already_in_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self._run_install(home, shell="/bin/bash", include_local_bin=True)
            self.assertFalse((home / ".bashrc").exists())
            cli = home / ".local" / "bin" / "o365-wine"
            self.assertTrue(cli.is_file())
            self.assertTrue(os.access(cli, os.X_OK))

    def test_one_line_install_works_in_same_terminal_via_system_bin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            sys_bin = root / "sysbin"
            sys_bin.mkdir()
            env = {
                "HOME": str(home),
                "PATH": f"{sys_bin}:/usr/bin:/bin",
                "SHELL": "/bin/bash",
                "XDG_DATA_HOME": str(home / ".local" / "share"),
                "O365_WINE_SYSTEM_BIN_DIR": str(sys_bin),
            }
            res = subprocess.run(
                ["bash", "-c", f'"{INSTALL_SH}" && o365-wine --version'],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            launcher = sys_bin / "o365-wine"
            self.assertTrue(launcher.is_file())
            self.assertTrue(os.access(launcher, os.X_OK))
            self.assertIn("Installed launcher at", res.stdout)
            self.assertIn("o365-wine 0.", res.stdout)
            self.assertNotIn("Run this in your current shell", res.stdout)

    def test_uses_writable_home_path_dir_without_system_bin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home_bin = home / "bin"
            home_bin.mkdir(parents=True)
            sys_bin = root / "sysbin"
            sys_bin.mkdir()
            env = {
                "HOME": str(home),
                "PATH": f"{home_bin}:{sys_bin}:/usr/bin:/bin",
                "SHELL": "/bin/bash",
                "XDG_DATA_HOME": str(home / ".local" / "share"),
                "O365_WINE_SYSTEM_BIN_DIR": str(sys_bin),
            }
            subprocess.run(
                ["bash", "-c", f'"{INSTALL_SH}" && o365-wine --version'],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertTrue((home_bin / "o365-wine").is_file())
            self.assertFalse((sys_bin / "o365-wine").exists())

    def test_does_not_clobber_unrelated_binary_in_system_bin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            sys_bin = root / "sysbin"
            sys_bin.mkdir()
            unrelated = sys_bin / "o365-wine"
            unrelated.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
            unrelated.chmod(0o755)
            res = self._run_install(
                home,
                shell="/bin/bash",
                extra_env={
                    "PATH": f"{sys_bin}:/usr/bin:/bin",
                    "O365_WINE_NO_SYSTEM_LINK": "0",
                    "O365_WINE_SYSTEM_BIN_DIR": str(sys_bin),
                },
            )
            self.assertIn("echo custom", unrelated.read_text(encoding="utf-8"))
            self.assertIn("Run this in your current shell", res.stdout)

    def test_reinstall_reuses_existing_managed_launcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            sys_bin = root / "sysbin"
            sys_bin.mkdir()
            extra = {
                "PATH": f"{sys_bin}:/usr/bin:/bin",
                "O365_WINE_NO_SYSTEM_LINK": "0",
                "O365_WINE_SYSTEM_BIN_DIR": str(sys_bin),
            }
            self._run_install(home, shell="/bin/bash", extra_env=extra)
            # Lock sys_bin read-only; second run should still succeed without writing
            sys_bin.chmod(0o555)
            try:
                res = self._run_install(home, shell="/bin/bash", extra_env=extra)
                self.assertIn(f"Installed launcher at {sys_bin / 'o365-wine'}", res.stdout)
            finally:
                sys_bin.chmod(0o755)

    def test_falls_back_to_doas_when_sudo_is_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            home.mkdir()
            sys_bin = root / "sysbin"
            sys_bin.mkdir()
            fake_bin = root / "fakebin"
            fake_bin.mkdir()

            fake_sudo = fake_bin / "sudo"
            fake_sudo.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            fake_sudo.chmod(0o755)

            fake_doas = fake_bin / "doas"
            fake_doas.write_text(
                "#!/bin/sh\n"
                '[ "$1" = "-n" ] && shift\n'
                'if [ "$1" = "true" ]; then exit 0; fi\n'
                f'chmod 0755 "{sys_bin}"\n'
                'exec "$@"\n',
                encoding="utf-8",
            )
            fake_doas.chmod(0o755)

            sys_bin.chmod(0o555)
            try:
                res = self._run_install(
                    home,
                    shell="/bin/bash",
                    extra_env={
                        "PATH": f"{fake_bin}:{sys_bin}:/usr/bin:/bin",
                        "O365_WINE_NO_SYSTEM_LINK": "0",
                        "O365_WINE_SYSTEM_BIN_DIR": str(sys_bin),
                    },
                )
                self.assertTrue((sys_bin / "o365-wine").is_file())
                self.assertIn(f"Installed launcher at {sys_bin / 'o365-wine'}", res.stdout)
            finally:
                sys_bin.chmod(0o755)


if __name__ == "__main__":
    unittest.main()
