#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/o365-wine/src"
BIN_DIR="${HOME}/.local/bin"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 (>= 3.9) is required." >&2
  exit 1
fi

python3 - <<'PY'
import sys
if sys.version_info < (3, 9):
    sys.exit("Error: Python 3.9 or newer is required.")
PY

echo "Installing o365-wine into ${APP_DIR} ..."
mkdir -p "${APP_DIR}" "${BIN_DIR}"
rm -rf "${APP_DIR}/o365_wine"
cp -r "${SCRIPT_DIR}/o365_wine" "${APP_DIR}/o365_wine"

cat > "${BIN_DIR}/o365-wine" <<EOF
#!/usr/bin/env bash
exec python3 -I -c 'import sys; sys.path.insert(0, sys.argv.pop(1)); from o365_wine.cli import main; sys.exit(main())' "${APP_DIR}" "\$@"
EOF
chmod +x "${BIN_DIR}/o365-wine"

echo "Installed CLI at ${BIN_DIR}/o365-wine"

_append_path_if_missing() {
  local rc_file="$1"
  local line="$2"
  mkdir -p "$(dirname "${rc_file}")"
  if [[ -f "${rc_file}" ]] && grep -Eq '^[[:space:]]*[^#]*\.local/bin' "${rc_file}"; then
    return 1
  fi
  {
    echo ""
    echo "# Added by o365-wine installer"
    echo "${line}"
  } >> "${rc_file}"
  return 0
}

case ":${PATH}:" in
  *":${BIN_DIR}:"*) ;;
  *)
    shell_name="$(basename "${SHELL:-}")"
    updated_files=()

    if [[ "${O365_WINE_NO_PATH_UPDATE:-0}" != "1" ]]; then
      fish_dir="${XDG_CONFIG_HOME:-$HOME/.config}/fish"
      if [[ "${shell_name}" == "fish" ]] || [[ -d "${fish_dir}" ]]; then
        fish_rc="${fish_dir}/config.fish"
        if _append_path_if_missing "${fish_rc}" 'fish_add_path -g "$HOME/.local/bin"'; then
          updated_files+=("${fish_rc}")
        fi
      fi
      zsh_rc="${ZDOTDIR:-$HOME}/.zshrc"
      if [[ "${shell_name}" == "zsh" ]] || [[ -f "${zsh_rc}" ]]; then
        if _append_path_if_missing "${zsh_rc}" 'export PATH="$HOME/.local/bin:$PATH"'; then
          updated_files+=("${zsh_rc}")
        fi
      fi
      if [[ "${shell_name}" == "bash" ]] || [[ -f "${HOME}/.bashrc" ]]; then
        if _append_path_if_missing "${HOME}/.bashrc" 'export PATH="$HOME/.local/bin:$PATH"'; then
          updated_files+=("${HOME}/.bashrc")
        fi
      fi
      if [[ ${#updated_files[@]} -eq 0 ]] && [[ "${shell_name}" != "fish" ]] && [[ "${shell_name}" != "zsh" ]] && [[ "${shell_name}" != "bash" ]]; then
        if _append_path_if_missing "${HOME}/.profile" 'export PATH="$HOME/.local/bin:$PATH"'; then
          updated_files+=("${HOME}/.profile")
        fi
      fi
    fi

    echo ""
    echo "Note: ${BIN_DIR} is not in your current shell PATH."
    if [[ ${#updated_files[@]} -gt 0 ]]; then
      echo "Added ${BIN_DIR} to: ${updated_files[*]}"
    fi
    if [[ "${shell_name}" == "fish" ]]; then
      echo "Run this in your current Fish session (or open a new terminal):"
      echo "  fish_add_path ~/.local/bin"
    else
      echo "Run this in your current shell (or open a new terminal):"
      echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
    fi
    ;;
esac

echo ""
echo "Next steps:"
echo "  1. Check system readiness:        o365-wine doctor"
echo "  2. Install patched Wine runner:   o365-wine runner install wine-o365"
echo "  3. Install Microsoft Office 365:  o365-wine install"
echo "  4. Launch Word:                   o365-wine word"
