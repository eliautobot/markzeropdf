#!/usr/bin/env bash
# Build every wheel the Android app needs that PyPI and Chaquopy do not have, for the ABIs named (default: both).
# Wheels already in the cache are kept. Results: $MARKZERO_ANDROID_CACHE/wheels/<abi>/*.whl
#
# Usage: packaging/android/build_wheels.sh [arm64-v8a] [x86_64]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ABIS=("$@"); [ ${#ABIS[@]} -gt 0 ] || ABIS=(arm64-v8a x86_64)
for abi in "${ABIS[@]}"; do
  "$HERE/build_pymupdf.sh" "$abi"
  "$HERE/build_rust_wheel.sh" jiter "$abi"
  "$HERE/build_rust_wheel.sh" pydantic-core "$abi"
done
source "$HERE/common.sh"
for abi in "${ABIS[@]}"; do ls -la "$(abi_dir "$abi")"; done
