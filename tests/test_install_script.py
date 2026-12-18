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


if __name__ == "__main__":
    unittest.main()
