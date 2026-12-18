#!/usr/bin/env bash
set -euo pipefail

# Build the o365-wine patched Wine 12.0-rc2 WoW64 runner from upstream source + patches.
#
# Usage:
#   ./scripts/build-patched-wine.sh [--prefix DIR] [--tarball PATH] [--jobs N]

WINE_TAG="wine-12.0-rc2"
RUNNER_NAME="wine-12.0-rc2-o365-wow64"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PATCH_DIR="${REPO_ROOT}/patches/wine-12.0-rc2"
WORK_DIR="${O365_WINE_BUILD_WORKDIR:-${HOME}/.cache/o365-wine/build}"
INSTALL_PREFIX="${HOME}/.local/share/o365-wine/runners/${RUNNER_NAME}"
TARBALL_OUT=""
JOBS="$(nproc 2>/dev/null || echo 4)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --prefix)
      INSTALL_PREFIX="$2"
      shift 2
      ;;
    --tarball)
      TARBALL_OUT="$2"
      shift 2
      ;;
    --workdir)
      WORK_DIR="$2"
      shift 2
      ;;
    --jobs|-j)
      JOBS="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

SRC_DIR="${WORK_DIR}/wine-src"
BUILD_DIR="${WORK_DIR}/wine-build"

mkdir -p "${WORK_DIR}"

if [[ ! -d "${SRC_DIR}/.git" ]]; then
  echo "==> Cloning Wine ${WINE_TAG} into ${SRC_DIR}"
  git clone --depth 1 --branch "${WINE_TAG}" https://gitlab.winehq.org/wine/wine.git "${SRC_DIR}"
else
  echo "==> Resetting existing Wine checkout in ${SRC_DIR} to ${WINE_TAG}"
  git -C "${SRC_DIR}" checkout -- .
  git -C "${SRC_DIR}" clean -fd
fi

echo "==> Applying o365-wine patches from ${PATCH_DIR}"
for patch in "${PATCH_DIR}"/*.patch; do
  echo "  -> $(basename "${patch}")"
  git -C "${SRC_DIR}" apply "${patch}"
done

mkdir -p "${BUILD_DIR}"
echo "==> Configuring Wine WoW64 (prefix=${INSTALL_PREFIX})"
(
  cd "${BUILD_DIR}"
  "${SRC_DIR}/configure" \
    --prefix="${INSTALL_PREFIX}" \
    --enable-archs=i386,x86_64 \
    --disable-tests
)

echo "==> Building Wine with ${JOBS} jobs"
make -C "${BUILD_DIR}" -j"${JOBS}"

echo "==> Installing patched Wine runner to ${INSTALL_PREFIX}"
mkdir -p "${INSTALL_PREFIX}"
make -C "${BUILD_DIR}" install

if [[ -n "${TARBALL_OUT}" ]]; then
  echo "==> Packaging release tarball to ${TARBALL_OUT}"
  mkdir -p "$(dirname "${TARBALL_OUT}")"
  tar -C "$(dirname "${INSTALL_PREFIX}")" -cJf "${TARBALL_OUT}" "$(basename "${INSTALL_PREFIX}")"
fi

echo "==> Done: ${INSTALL_PREFIX}/bin/wine"
"${INSTALL_PREFIX}/bin/wine" --version
