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

_path_contains() {
  local needle="${1%/}"
  local entry
  local -a entries
  IFS=':' read -r -a entries <<< "${PATH}"
  for entry in "${entries[@]}"; do
    if [[ "${entry%/}" == "${needle}" ]]; then
      return 0
    fi
  done
  return 1
}

_has_tty() {
  [[ -t 0 ]] && return 0
  { exec 3</dev/tty; } 2>/dev/null || return 1
  exec 3<&-
  return 0
}

_is_managed_launcher() {
  local candidate="$1"
  if [[ -L "${candidate}" ]]; then
    local resolved
    resolved="$(readlink -f "${candidate}" 2>/dev/null || true)"
    [[ "${resolved}" == "${BIN_DIR}/o365-wine" ]] && return 0
  fi
  if [[ -f "${candidate}" && -x "${candidate}" ]] && grep -Fq '# Managed by o365-wine installer' "${candidate}" 2>/dev/null; then
    return 0
  fi
  return 1
}

_find_writable_home_path_dir() {
  local entry clean
  local -a entries
  IFS=':' read -r -a entries <<< "${PATH}"
  for entry in "${entries[@]}"; do
    clean="${entry%/}"
    [[ -z "${clean}" || "${clean}" != /* ]] && continue
    [[ "${clean}" == "${BIN_DIR%/}" ]] && continue
    if [[ "${clean}" == "${HOME%/}/"* && -d "${clean}" && -w "${clean}" ]]; then
      printf '%s\n' "${clean}"
      return 0
    fi
  done
  return 1
}

_install_path_launcher() {
  local existing_cmd
  existing_cmd="$(command -v o365-wine 2>/dev/null || true)"
  if [[ -n "${existing_cmd}" ]]; then
    if _is_managed_launcher "${existing_cmd}"; then
      LAUNCHER_PATH="${existing_cmd}"
      return 0
    fi
    return 1
  fi

  local tmp_wrapper
  tmp_wrapper="$(mktemp)"
  cat > "${tmp_wrapper}" <<'EOF'
#!/usr/bin/env bash
# Managed by o365-wine installer
if [[ -x "${HOME}/.local/bin/o365-wine" ]]; then
  exec "${HOME}/.local/bin/o365-wine" "$@"
fi
echo "o365-wine is not installed for user ${USER:-$(id -un)}. Run ./install.sh first." >&2
exit 127
EOF

  local home_bin_dir
  if home_bin_dir="$(_find_writable_home_path_dir)"; then
    local home_target="${home_bin_dir}/o365-wine"
    if [[ ! -e "${home_target}" && ! -L "${home_target}" ]] || _is_managed_launcher "${home_target}"; then
      if install -m 0755 "${tmp_wrapper}" "${home_target}"; then
        rm -f "${tmp_wrapper}"
        LAUNCHER_PATH="${home_target}"
        return 0
      fi
    fi
  fi

  local sys_bin_dir="${O365_WINE_SYSTEM_BIN_DIR:-/usr/local/bin}"
  sys_bin_dir="${sys_bin_dir%/}"
  if [[ -n "${sys_bin_dir}" ]] && _path_contains "${sys_bin_dir}"; then
    local target="${sys_bin_dir}/o365-wine"
    if [[ -e "${target}" || -L "${target}" ]] && ! _is_managed_launcher "${target}"; then
      rm -f "${tmp_wrapper}"
      return 1
    fi
    if [[ -d "${sys_bin_dir}" && -w "${sys_bin_dir}" ]] || [[ ! -e "${sys_bin_dir}" && -w "$(dirname "${sys_bin_dir}")" ]]; then
      if mkdir -p "${sys_bin_dir}" && install -m 0755 "${tmp_wrapper}" "${target}"; then
        rm -f "${tmp_wrapper}"
        LAUNCHER_PATH="${target}"
        return 0
      fi
    elif command -v sudo >/dev/null 2>&1; then
      if sudo -n true 2>/dev/null; then
        if sudo -n mkdir -p "${sys_bin_dir}" && sudo -n install -m 0755 "${tmp_wrapper}" "${target}"; then
          rm -f "${tmp_wrapper}"
          LAUNCHER_PATH="${target}"
          return 0
        fi
      elif _has_tty; then
        echo "Installing launcher at ${target} so o365-wine works in this terminal (sudo required)..."
        if sudo mkdir -p "${sys_bin_dir}" && sudo install -m 0755 "${tmp_wrapper}" "${target}"; then
          rm -f "${tmp_wrapper}"
          LAUNCHER_PATH="${target}"
          return 0
        fi
      fi
    elif command -v doas >/dev/null 2>&1; then
      if doas -n true 2>/dev/null; then
        if doas -n mkdir -p "${sys_bin_dir}" && doas -n install -m 0755 "${tmp_wrapper}" "${target}"; then
          rm -f "${tmp_wrapper}"
          LAUNCHER_PATH="${target}"
          return 0
        fi
      elif _has_tty; then
        echo "Installing launcher at ${target} so o365-wine works in this terminal (doas required)..."
        if doas mkdir -p "${sys_bin_dir}" && doas install -m 0755 "${tmp_wrapper}" "${target}"; then
          rm -f "${tmp_wrapper}"
          LAUNCHER_PATH="${target}"
          return 0
        fi
      fi
    fi
  fi

  rm -f "${tmp_wrapper}"
  return 1
}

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

if ! _path_contains "${BIN_DIR}"; then
  shell_name="$(basename "${SHELL:-}")"
  updated_files=()
  LAUNCHER_PATH=""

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
    if [[ "${shell_name}" != "fish" ]] && [[ "${shell_name}" != "zsh" ]] && [[ "${shell_name}" != "bash" ]]; then
      if _append_path_if_missing "${HOME}/.profile" 'export PATH="$HOME/.local/bin:$PATH"'; then
        updated_files+=("${HOME}/.profile")
      fi
    fi
  fi

  if [[ "${O365_WINE_NO_SYSTEM_LINK:-0}" != "1" ]]; then
    _install_path_launcher || true
  fi

  if [[ -n "${LAUNCHER_PATH}" ]]; then
    echo "Installed launcher at ${LAUNCHER_PATH} (ready in this terminal)"
    if [[ ${#updated_files[@]} -gt 0 ]]; then
      echo "Added ${BIN_DIR} to: ${updated_files[*]}"
    fi
  else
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
  fi
fi

echo ""
echo "Next steps:"
echo "  1. Check system readiness:        o365-wine doctor"
echo "  2. Install patched Wine runner:   o365-wine runner install wine-o365"
echo "  3. Install Microsoft Office 365:  o365-wine install"
echo "  4. Launch Word:                   o365-wine word"
