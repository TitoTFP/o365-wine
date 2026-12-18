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

case ":${PATH}:" in
  *":${BIN_DIR}:"*) ;;
  *)
    echo ""
    echo "Note: ${BIN_DIR} is not in your PATH. Add this to ~/.bashrc or ~/.zshrc:"
    echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
    ;;
esac

echo ""
echo "Next steps:"
echo "  1. Check system readiness:        o365-wine doctor"
echo "  2. Install modern Wine runner:    o365-wine runner install wine-wow64"
echo "  3. Install Microsoft Office 365:  o365-wine install"
echo "  4. Launch Word:                   o365-wine word"
